"""CEC basics, the backend interface, and the backend that talks to SteamOS's cecd."""

from __future__ import annotations

import enum
import fcntl
import os
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .bus import Bus, BusError

CECD = "com.steampowered.CecDaemon1"
CECD_ROOT = "/com/steampowered/CecDaemon1"
CECD_DEVICE = "com.steampowered.CecDaemon1.CecDevice1"
TV = 0
INVALID_PHYS = 0xFFFF

OP_TEXT_VIEW_ON = 0x0D
OP_GIVE_OSD_NAME = 0x46
OP_SET_OSD_NAME = 0x47
OP_GIVE_POWER = 0x8F
OP_REPORT_POWER = 0x90


class CecError(Exception):
    """A CEC action could not be carried out."""


class NoDevice(CecError):
    """There is no usable CEC adapter right now."""


class NoReply(CecError):
    """The TV did not acknowledge or answer."""


class Denied(CecError):
    """This user is not allowed to use the adapter or service."""


class Power(enum.IntEnum):
    ON = 0
    STANDBY = 1
    TURNING_ON = 2
    TURNING_OFF = 3


def format_phys(value: int) -> str:
    return ".".join(f"{(value >> shift) & 0xF:x}" for shift in (12, 8, 4, 0))


def valid_phys(value: int | None) -> bool:
    """0.0.0.0 belongs to the TV itself, and f.f.f.f means 'none'."""
    return value is not None and 0 < value < INVALID_PHYS


class Backend(Protocol):
    def physical_address(self) -> int: ...
    def logical_addresses(self) -> list[int]: ...
    def is_active(self) -> bool | None: ...
    def tv_present(self) -> bool: ...
    def tv_power(self) -> Power | None: ...
    def tv_name(self) -> str | None: ...
    def tv_standby(self) -> None: ...
    def tv_wake(self) -> None: ...
    def text_view_on(self) -> None: ...
    def set_active_source(self) -> None: ...
    def refresh(self, attempt: int = 1) -> None: ...


def _translate(exc: BusError) -> CecError:
    name = exc.name
    if ".TxError." in name or name == "timeout" or "Timeout" in name:
        return NoReply(str(exc))
    if name.endswith((".AccessDenied", ".AuthFailed")) or "Permission" in exc.text:
        return Denied(str(exc))
    if name.endswith((".ServiceUnknown", ".UnknownObject", ".NoReply", ".NameHasNoOwner")):
        return NoDevice(str(exc))
    if name in ("connect", "connection"):
        return NoDevice(str(exc))
    return CecError(str(exc))


class CecdBackend:
    """Uses cecd for everything, so SteamOS stays the only sender on the CEC bus."""

    def __init__(self, timeout: float = 1.5) -> None:
        self._timeout = timeout

    def _device(self, bus: Bus) -> str:
        body = bus.call(
            CECD, CECD_ROOT, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"
        )
        found: list[tuple[bool, str]] = []
        for path, interfaces in body[0].items():
            props = interfaces.get(CECD_DEVICE)
            if props is not None:
                phys = props.get("PhysicalAddress", ("q", INVALID_PHYS))[1]
                found.append((not valid_phys(phys), path))
        if not found:
            raise NoDevice("cecd is running but has no CEC adapter")
        return min(found)[1]

    def _call(
        self, method: str, sig: str | None = None, body: tuple[object, ...] = ()
    ) -> tuple[object, ...]:
        try:
            with Bus("SESSION", self._timeout) as bus:
                return bus.call(CECD, self._device(bus), CECD_DEVICE, method, sig, body)
        except BusError as exc:
            raise _translate(exc) from exc

    def _get(self, prop: str) -> object:
        try:
            with Bus("SESSION", self._timeout) as bus:
                value: object = bus.get(CECD, self._device(bus), CECD_DEVICE, prop)
                return value
        except BusError as exc:
            raise _translate(exc) from exc

    def _ask(self, opcode: int, reply: int) -> bytes:
        body = self._call("SendReceiveRawMessage", "ayyyq", (bytes([opcode]), TV, reply, 1000))
        raw: bytes = bytes(body[0])  # type: ignore[call-overload]
        if not raw or raw[0] != reply:
            raise NoReply("the TV refused the question")
        return raw[1:]

    def physical_address(self) -> int:
        return int(self._get("PhysicalAddress"))  # type: ignore[call-overload,no-any-return]

    def logical_addresses(self) -> list[int]:
        return list(bytes(self._get("LogicalAddresses")))  # type: ignore[call-overload]

    def is_active(self) -> bool | None:
        return bool(self._get("Active"))

    def tv_present(self) -> bool:
        try:
            self._call("Poll", "y", (TV,))
        except NoReply:
            return False
        return True

    def tv_power(self) -> Power | None:
        try:
            raw = self._ask(OP_GIVE_POWER, OP_REPORT_POWER)
            return Power(raw[0])
        except (NoReply, IndexError, ValueError):
            return None

    def tv_name(self) -> str | None:
        try:
            raw = self._ask(OP_GIVE_OSD_NAME, OP_SET_OSD_NAME)
        except NoReply:
            return None
        name = "".join(chr(b) for b in raw if 32 <= b < 127).strip()
        return name or None

    def tv_standby(self) -> None:
        self._call("Standby", "y", (TV,))

    def tv_wake(self) -> None:
        self._call("Wake")

    def text_view_on(self) -> None:
        self._call("SendRawMessage", "ayy", (bytes([OP_TEXT_VIEW_ON]), TV))

    def set_active_source(self) -> None:
        self._call("SetActiveSource", "i", (-1,))

    def refresh(self, attempt: int = 1) -> None:
        """Make cecd give up its CEC address and claim it again.

        That makes the kernel switch CEC off and on inside a DisplayPort adapter, which some
        adapters need after sleep. cecd also works out afresh whether this PC is showing.
        The gentle way comes first; a second attempt restarts the service.
        """
        if attempt > 1:
            from .host import run_host

            if run_host(["systemctl", "--user", "restart", "cecd.service"], 15).returncode:
                raise CecError("SteamOS's CEC service did not restart")
            return
        try:
            with Bus("SESSION", 5.0) as bus:
                bus.call(CECD, f"{CECD_ROOT}/Daemon", f"{CECD}.Config1", "Reload")
        except BusError as exc:
            raise _translate(exc) from exc


# --- Read-only look at the kernel's CEC devices, used only for diagnosis -------------------

_CAPS = struct.Struct("=32s32sIII")
_LOG_ADDRS = struct.Struct("=4BHBBII15s4s4s4s48sx")


def _ior(direction: int, number: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (ord("a") << 8) | number


CEC_ADAP_G_CAPS = _ior(3, 0, _CAPS.size)
CEC_ADAP_G_PHYS_ADDR = _ior(2, 1, 2)
CEC_ADAP_G_LOG_ADDRS = _ior(2, 3, _LOG_ADDRS.size)


@dataclass
class KernelDevice:
    path: str
    driver: str = ""
    name: str = ""
    physical: int = INVALID_PHYS
    logical: list[int] = field(default_factory=list)
    error: str = ""  # "", "denied", "busy" or "failed"


def read_kernel_device(path: Path) -> KernelDevice:
    """Read an adapter's state. These ioctls are queries and change nothing."""
    dev = KernelDevice(str(path))
    try:
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
    except PermissionError:
        dev.error = "denied"
        return dev
    except OSError:
        dev.error = "failed"
        return dev
    try:
        buf = bytearray(_CAPS.size)
        fcntl.ioctl(fd, CEC_ADAP_G_CAPS, buf)
        driver, name, _, _, _ = _CAPS.unpack(buf)
        dev.driver = driver.split(b"\0")[0].decode("ascii", "replace")
        dev.name = name.split(b"\0")[0].decode("ascii", "replace")
        phys = bytearray(2)
        fcntl.ioctl(fd, CEC_ADAP_G_PHYS_ADDR, phys)
        dev.physical = struct.unpack("=H", phys)[0]
        logs = bytearray(_LOG_ADDRS.size)
        fcntl.ioctl(fd, CEC_ADAP_G_LOG_ADDRS, logs)
        fields = _LOG_ADDRS.unpack(logs)
        dev.logical = [a for a in fields[:4][: fields[6]] if a < 15]
    except OSError:
        dev.error = "failed"
    finally:
        os.close(fd)
    return dev


def list_kernel_devices(dev_dir: Path) -> list[KernelDevice]:
    nodes = [p for p in dev_dir.glob("cec*") if re.fullmatch(r"cec\d+", p.name)]
    return [read_kernel_device(p) for p in sorted(nodes)]
