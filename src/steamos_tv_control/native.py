"""SteamOS's own CEC settings: read them, change them, put them back."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from .bus import Bus, BusError
from .cec import CECD, CECD_ROOT

log = logging.getLogger("steamos-tv-control")

MANAGER = "com.steampowered.SteamOSManager1"
MANAGER_PATH = "/com/steampowered/SteamOSManager1"
CEC2 = "com.steampowered.SteamOSManager1.HdmiCec2"
CEC1 = "com.steampowered.SteamOSManager1.HdmiCec1"
CONFIG = "com.steampowered.CecDaemon1.Config1"


@dataclass(frozen=True)
class NativeState:
    """What SteamOS will do. None means SteamOS did not say."""

    running: bool = False
    wake_tv: bool | None = None
    suspend_tv: bool | None = None
    allow_standby: bool | None = None
    control: str = ""  # "HdmiCec2", "HdmiCec1" or "" when it cannot be changed by the app
    manager_wake_tv: bool | None = None  # what the settings screen believes
    manager_suspend_tv: bool | None = None

    @property
    def out_of_step(self) -> bool:
        """The settings screen says one thing and the running service another (issue 2916)."""
        return (
            self.manager_suspend_tv is not None and self.manager_suspend_tv != self.suspend_tv
        ) or (self.manager_wake_tv is not None and self.manager_wake_tv != self.wake_tv)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Native(Protocol):
    def read(self, quick: bool = False) -> NativeState: ...
    def write(self, wake_tv: bool, suspend_tv: bool) -> NativeState: ...


class SteamOsNative:
    def read(self, quick: bool = False) -> NativeState:
        """``quick`` asks only cecd, because the PC waits just a few seconds before sleep."""
        try:
            with Bus("SESSION", 1.0 if quick else 2.0) as bus:
                try:
                    cfg = bus.get_all(CECD, f"{CECD_ROOT}/Daemon", CONFIG)
                except BusError:
                    return NativeState()
                control, mgr_wake, mgr_suspend = "", None, None
                if quick:
                    return self._state(cfg, control, mgr_wake, mgr_suspend)
                try:
                    props = bus.get_all(MANAGER, MANAGER_PATH, CEC2)
                    if "WakeTv" in props and "SuspendTv" in props:
                        control = "HdmiCec2"
                        mgr_wake, mgr_suspend = bool(props["WakeTv"]), bool(props["SuspendTv"])
                except BusError:
                    pass
                if not control:
                    try:
                        bus.get(MANAGER, MANAGER_PATH, CEC1, "HdmiCecState")
                        control = "HdmiCec1"
                    except BusError:
                        pass
        except BusError:
            return NativeState()
        return self._state(cfg, control, mgr_wake, mgr_suspend)

    @staticmethod
    def _state(
        cfg: dict[str, Any], control: str, mgr_wake: bool | None, mgr_suspend: bool | None
    ) -> NativeState:
        return NativeState(
            running=True,
            wake_tv=_flag(cfg, "WakeTv"),
            suspend_tv=_flag(cfg, "SuspendTv"),
            allow_standby=_flag(cfg, "AllowStandby"),
            control=control,
            manager_wake_tv=mgr_wake,
            manager_suspend_tv=mgr_suspend,
        )

    def write(self, wake_tv: bool, suspend_tv: bool) -> NativeState:
        """Change settings through SteamOS Manager, exactly as the settings screen does."""
        try:
            self._write(self.read(), wake_tv, suspend_tv)
        except BusError as exc:
            log.warning("SteamOS refused a CEC setting: %s", exc)
        return self.read()  # callers compare this with what they asked for

    @staticmethod
    def _write(state: NativeState, wake_tv: bool, suspend_tv: bool) -> None:
        with Bus("SESSION", 5.0) as bus:
            if state.control == "HdmiCec2":
                for prop, want, screen, live in (
                    ("WakeTv", wake_tv, state.manager_wake_tv, state.wake_tv),
                    ("SuspendTv", suspend_tv, state.manager_suspend_tv, state.suspend_tv),
                ):
                    if screen == want and live == want:
                        continue
                    if screen == want:  # out of step: toggling is the known cure (issue 2916)
                        bus.set(MANAGER, MANAGER_PATH, CEC2, prop, "b", not want)
                    bus.set(MANAGER, MANAGER_PATH, CEC2, prop, "b", want)
            elif state.control == "HdmiCec1" and state.wake_tv != wake_tv:
                # 1 = remote control only, 2 = also wake the TV. No sleep option at this level.
                bus.set(MANAGER, MANAGER_PATH, CEC1, "HdmiCecState", "u", 2 if wake_tv else 1)


def _flag(cfg: dict[str, Any], key: str) -> bool | None:
    return bool(cfg[key]) if key in cfg else None
