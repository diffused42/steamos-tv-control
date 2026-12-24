"""A pretend TV, adapter and SteamOS. Used by the tests and by ``--simulate``."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import rootsteps
from .cec import CecError, Denied, NoDevice, NoReply, Power
from .engine import Engine, Policy
from .livetest import LiveTest, StepResult
from .native import NativeState

SCENARIOS = {
    "good": "Everything works",
    "native-off": "SteamOS's TV options are off and controller wake is disabled",
    "slow": "The adapter takes 8 seconds to return after sleep",
    "no-adapter": "No CEC adapter",
    "loses-cec": "The adapter stops passing CEC after sleep",
    "silent": "The TV does not answer",
    "bad-address": "The adapter has no valid address",
    "denied": "The user may not use CEC",
}


@dataclass
class SimTv:
    """A TV and adapter with their own clock. Records every command it receives."""

    device: bool = True
    denied: bool = False
    phys: int = 0x1000
    logical: tuple[int, ...] = (4,)
    answers: bool = True
    reacts: bool = True
    reports_power: bool = True
    power: Power = Power.ON
    showing_pc: bool = True
    turn_on_seconds: float = 2.0
    wakes_ignored: int = 0  # how many wake commands are lost before one works
    ready_after: float = 0.0  # adapter returns this long after resume
    address_after: float = 0.0  # valid address appears this long after resume
    announces: bool = False  # the TV tells others when an app changes the input
    loses_cec_in_sleep: bool = False  # like UGREEN adapters: looks fine, but passes nothing
    refresh_works: bool = True
    believed: bool | None = None  # what cecd thinks is showing, once it differs from the truth
    now: float = 0.0
    log: list[str] = field(default_factory=list)
    _resumed: float = 0.0
    _on_at: float | None = None
    _dead: bool = False

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        if self._on_at is not None and self.now >= self._on_at:
            self.power, self._on_at = Power.ON, None

    def clock(self) -> float:
        return self.now

    def resume(self) -> None:
        self._resumed = self.now
        self._dead = self.loses_cec_in_sleep
        self.believed = True  # cecd assumes this on every resume

    def pick_input_by_remote(self, pc: bool) -> None:
        self.showing_pc, self.believed = pc, None

    def _check(self) -> None:
        if self.denied:
            raise Denied("org.freedesktop.DBus.Error.AccessDenied")
        if not self.device or self.now - self._resumed < self.ready_after:
            raise NoDevice("no adapter")

    def _send(self, name: str) -> None:
        self._check()
        self.log.append(name)
        if not self.answers or self._dead:
            raise NoReply("TxError.Nack")

    # Backend protocol
    def physical_address(self) -> int:
        self._check()
        return self.phys if self.now - self._resumed >= self.address_after else 0xFFFF

    def logical_addresses(self) -> list[int]:
        self._check()
        return list(self.logical) if self.now - self._resumed >= self.address_after else []

    def is_active(self) -> bool | None:
        self._check()
        return self.showing_pc if self.believed is None else self.believed

    def tv_present(self) -> bool:
        self._check()
        return self.answers and not self._dead

    def tv_power(self) -> Power | None:
        self._check()
        return self.power if self.tv_present() and self.reports_power else None

    def tv_name(self) -> str | None:
        self._check()
        return "TV" if self.answers else None

    def tv_standby(self) -> None:
        self._send("standby")
        if self.reacts:
            self.power, self._on_at = Power.STANDBY, None

    def tv_wake(self) -> None:
        self._send("wake")
        self._try_on()

    def text_view_on(self) -> None:
        self._send("text_view_on")

    def set_active_source(self) -> None:
        self._send("active_source")
        if self.reacts and self.power is Power.ON and not self.showing_pc:
            # Sending this does not update cecd's own idea; only a message from the TV does.
            self.believed = True if self.announces else bool(self.believed)
            self.showing_pc = True

    def refresh(self, attempt: int = 1) -> None:
        """cecd drops and reclaims its address, and then assumes the PC is showing."""
        if not self.device:
            raise NoDevice("no adapter")
        self.log.append("refresh")
        if self.refresh_works:
            self._dead = False
        self.believed = True

    def _try_on(self) -> None:
        if self.wakes_ignored > 0:
            self.wakes_ignored -= 1
        elif self.reacts and self.power is not Power.ON and self._on_at is None:
            self.power, self._on_at = Power.TURNING_ON, self.now + self.turn_on_seconds


@dataclass
class SimNative:
    state: NativeState = field(
        default_factory=lambda: NativeState(
            running=True, wake_tv=True, suspend_tv=True, allow_standby=False,
            control="HdmiCec2", manager_wake_tv=True, manager_suspend_tv=True,
        )
    )
    accepts: bool = True
    writes: list[tuple[bool, bool]] = field(default_factory=list)

    def read(self, quick: bool = False) -> NativeState:
        return self.state

    def write(self, wake_tv: bool, suspend_tv: bool) -> NativeState:
        self.writes.append((wake_tv, suspend_tv))
        if self.accepts:
            self.state = replace(
                self.state, wake_tv=wake_tv, suspend_tv=suspend_tv,
                manager_wake_tv=wake_tv, manager_suspend_tv=suspend_tv,
            )
        return self.state


class SimSystemctl:
    """Stands in for ``systemctl --user``."""

    def __init__(self) -> None:
        self.enabled = False
        self.active = False
        self.calls: list[str] = []

    def __call__(self, args: list[str]) -> int:
        verb = args[0]
        self.calls.append(" ".join(args))
        if verb == "enable":
            self.enabled = True
        elif verb == "disable":
            self.enabled = self.active = False
        elif verb == "restart":
            self.active = True
        elif verb == "is-enabled":
            return 0 if self.enabled else 1
        elif verb == "is-active":
            return 0 if self.active else 3
        return 0


def sim_root_run(root: Path) -> Callable[[str, str, str], None]:
    """Runs the real admin script, confined to a pretend system folder."""

    def run(action: str, usb_id: str = "none", pci: str = "none") -> None:
        done = subprocess.run(
            ["/bin/sh", "-c", rootsteps.script(str(root)), "sim", action, usb_id, pci],
            capture_output=True, text=True, check=False,
        )
        if done.returncode:
            raise rootsteps.RootStepError(done.stderr.strip())

    return run


def make_edid(
    maker: str = "SAM", product: int = 0x70A4, name: str = "SAMSUNG", phys: int = 0x1000,
    vics: tuple[int, ...] = (97, 96, 95, 16, 4), serial: int = 12345,
) -> bytes:
    """A small valid EDID like a 60 Hz 4K TV's."""
    base = bytearray(128)
    base[0:8] = bytes.fromhex("00ffffffffffff00")
    code = sum((ord(c) - 64) << s for c, s in zip(maker, (10, 5, 0), strict=True))
    base[8:10] = code.to_bytes(2, "big")
    base[10:12] = product.to_bytes(2, "little")
    base[12:16] = serial.to_bytes(4, "little")
    base[18:20] = b"\x01\x03"
    # 1920x1080 at 60 Hz detailed timing
    base[54:72] = bytes.fromhex("023a801871382d40582c4500c48e2100001e")
    base[72:77] = b"\0\0\0\xfc\0"
    base[77:90] = (name.encode() + b"\n").ljust(13, b" ")[:13]
    base[90:95] = b"\0\0\0\x10\0"
    base[108:113] = b"\0\0\0\x10\0"
    base[126] = 1
    base[127] = -sum(base[:127]) % 256
    ext = bytearray(128)
    blocks = bytes([0x40 | len(vics), *vics])
    blocks += bytes([0x60 | 5, 0x03, 0x0C, 0x00]) + phys.to_bytes(2, "big")
    ext[0:4] = bytes([2, 3, 4 + len(blocks), 0])
    ext[4 : 4 + len(blocks)] = blocks
    ext[127] = -sum(ext[:127]) % 256
    return bytes(base + ext)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def build_root(
    root: Path, wakeup: str = "enabled", pci_wakeup: str = "enabled", hub_wakeup: str = "disabled",
    usb_id: str = "28de:1304", edid: bytes | None = None,
) -> Path:
    """A pretend SteamOS file system holding everything the checks read."""
    shutil.rmtree(root, ignore_errors=True)
    _write(root / "etc/os-release",
           'NAME="SteamOS"\nPRETTY_NAME="SteamOS"\nID=steamos\nVERSION_ID="3.8.28"\n'
           'BUILD_ID="20260922.1"\n')
    _write(root / "proc/sys/kernel/osrelease", "6.18.50-valve2-1-neptune-618\n")
    card = root / "sys/class/drm/card1"
    _write(card / "device/uevent", "DRIVER=amdgpu\nPCI_ID=1002:7590\n")
    _write(root / "usr/share/hwdata/pci.ids",
           "1002  Advanced Micro Devices, Inc. [AMD/ATI]\n"
           "\t7590  Navi 44 [Radeon RX 9060 XT]\n")
    conn = root / "sys/class/drm/card1-DP-1"
    _write(conn / "status", "connected\n")
    (conn / "edid").write_bytes(make_edid() if edid is None else edid)
    _write(root / "sys/class/drm/card1-HDMI-A-1/status", "disconnected\n")
    _write(root / "sys/power/state", "freeze mem disk\n")
    _write(root / "sys/power/mem_sleep", "s2idle [deep]\n")
    pci = root / "sys/devices/pci0000:00/0000:00:02.1/0000:0c:00.0"
    _write(pci / "power/wakeup", pci_wakeup + "\n")
    hub = pci / "usb1"
    _write(hub / "idVendor", "1d6b\n")
    _write(hub / "idProduct", "0002\n")
    _write(hub / "power/wakeup", hub_wakeup + "\n")
    bus = root / "sys/bus/usb/devices"
    bus.mkdir(parents=True)
    pci_bus = root / "sys/bus/pci/devices"
    pci_bus.mkdir(parents=True)
    (pci_bus / "0000:0c:00.0").symlink_to(pci)
    (bus / "usb1").symlink_to(hub)
    if usb_id:
        puck = hub / "1-5"
        _write(puck / "idVendor", usb_id[:4] + "\n")
        _write(puck / "idProduct", usb_id[5:] + "\n")
        _write(puck / "product", "Steam Controller Puck\n")
        _write(puck / "power/wakeup", wakeup + "\n")
        (bus / "1-5").symlink_to(puck)
    (root / "dev").mkdir()
    (root / "dev/cec0").write_bytes(b"")
    return root


class SimLiveTest(LiveTest):
    """The guided test with sleep replaced by a pretend one."""

    def run_sleep(self, tell: Callable[[str], None]) -> StepResult:
        tell("Pretending to sleep")
        engine = self.make_engine(lambda: False)
        slept = engine.before_sleep()
        tv = engine.backend
        if isinstance(tv, SimTv):
            if slept.code == "native":
                tv.power = Power.STANDBY
            tv.sleep(60)
            tv.resume()
        self.sleep(0.2)
        woke = engine.after_resume()
        return StepResult(
            slept.ok and woke.ok, f"Sleep: {slept.text} Wake: {woke.text}", slept.code, woke.code
        )


@dataclass
class SimWorld:
    root: Path
    tv: SimTv
    native: SimNative
    systemctl: SimSystemctl

    def engine(self, cancelled: Callable[[], bool]) -> Engine:
        return Engine(self.tv, self.native, Policy(), self.tv.clock, self.tv.sleep, cancelled)


def scenario(name: str, root: Path) -> SimWorld:
    if name not in SCENARIOS:
        raise CecError(f"Unknown scenario {name}")
    tv, native = SimTv(), SimNative()
    build_root(root, wakeup="disabled" if name == "native-off" else "enabled")
    if name == "native-off":
        native.state = replace(
            native.state, wake_tv=False, suspend_tv=False,
            manager_wake_tv=False, manager_suspend_tv=False,
        )
    elif name == "slow":
        tv.ready_after, tv.address_after = 5.0, 8.0
    elif name == "no-adapter":
        tv.device = False
        (root / "dev/cec0").unlink()
    elif name == "loses-cec":
        tv.loses_cec_in_sleep = True
    elif name == "silent":
        tv.answers = False
    elif name == "bad-address":
        tv.phys, tv.logical = 0xFFFF, ()
    elif name == "denied":
        tv.denied = True
    return SimWorld(root, tv, native, SimSystemctl())
