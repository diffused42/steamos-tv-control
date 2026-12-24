"""The read-only checks. Each gives Pass, Fail or Unknown and says how to fix it."""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass, field

from .cec import Backend, CecError, Denied, NoDevice, format_phys, valid_phys
from .host import Host, UsbDevice
from .native import Native, NativeState


class Status(enum.StrEnum):
    PASS = "Pass"  # noqa: S105
    FAIL = "Fail"
    UNKNOWN = "Unknown"


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    status: Status
    detail: str
    fix: str = ""


@dataclass
class Diagnosis:
    checks: list[Check]
    tv_key: str = ""
    tv_label: str = ""
    native: NativeState = field(default_factory=NativeState)

    def get(self, check_id: str) -> Check:
        return next(c for c in self.checks if c.id == check_id)

    def status(self, check_id: str) -> Status:
        return self.get(check_id).status


P, F, U = Status.PASS, Status.FAIL, Status.UNKNOWN


def diagnose(
    host: Host, backend: Backend, native: Native, progress: Callable[[str], None] = lambda _: None
) -> Diagnosis:
    progress("Reading SteamOS and graphics details")
    state = native.read()
    checks = [_steamos(host), _gpu(host)]
    progress("Looking for the CEC adapter")
    checks.append(_device(host, state))
    phys, address = _address(backend, checks[-1].status)
    checks.append(address)
    display = host.tv(phys)
    progress("Asking the TV to identify itself")
    checks.append(_tv(backend, display.info.label if display else "", address.status))
    checks.append(_native(state))
    checks.append(_conflicts(host))
    progress("Checking the controller")
    pads = host.controllers()
    checks.append(_controller(pads))
    checks.append(_usb_wake(pads))
    checks.append(_sleep(host))
    checks.append(_modes(host, phys))
    return Diagnosis(
        checks,
        display.info.key if display else "",
        display.info.label if display else "",
        state,
    )


def _steamos(host: Host) -> Check:
    rel = host.os_release()
    title = "SteamOS version"
    if not rel:
        return Check("steamos", title, U, "Could not read the system version.")
    name = f"{rel.get('PRETTY_NAME') or rel.get('NAME', 'Linux')}"
    version = rel.get("VERSION_ID", "")
    detail = f"{name} {version}".strip() if version not in name else name
    build = rel.get("BUILD_ID")
    detail += f", build {build}" if build else ""
    if rel.get("ID") != "steamos":
        return Check(
            "steamos", title, F, f"This is {detail}, not SteamOS.",
            "Run the app on the SteamOS PC. Other systems are not supported.",
        )
    return Check("steamos", title, P, f"{detail}, kernel {host.kernel()}")


def _gpu(host: Host) -> Check:
    gpus = host.gpus()
    if not gpus:
        return Check("gpu", "Graphics card and driver", U, "No graphics card was listed.")
    text = "; ".join(f"{name or 'PCI ' + pci}, driver {drv or 'none'}" for pci, drv, name in gpus)
    if any(drv == "amdgpu" for _, drv, _ in gpus):
        return Check("gpu", "Graphics card and driver", P, text)
    return Check(
        "gpu", "Graphics card and driver", U, text,
        "CEC through a DisplayPort adapter is best supported on AMD cards. The live test decides.",
    )


def _device(host: Host, state: NativeState) -> Check:
    title = "CEC adapter"
    devices = host.cec_devices()
    if not devices:
        return Check(
            "cec_device", title, F, "SteamOS does not see any CEC adapter.",
            "Turn the TV on, set its input to the PC, and reseat the adapter in a DisplayPort "
            "socket on the graphics card. If this still fails, the adapter does not pass CEC and "
            "a different one is needed.",
        )
    names = ", ".join(f"{d.path} ({d.name or d.driver or 'details not readable'})" for d in devices)
    if not state.running and all(d.error == "denied" for d in devices):
        return Check(
            "cec_device", title, F, f"Found {names}, but this user may not use it.",
            "Restart the PC. If it still fails, update SteamOS, which sets this permission.",
        )
    return Check("cec_device", title, P, f"Found {names}")


def _address(backend: Backend, device: Status) -> tuple[int | None, Check]:
    title = "CEC address"
    if device is F:
        return None, Check("cec_address", title, U, "Needs a working CEC adapter first.")
    fix = (
        "Turn the TV on, set its input to the PC, and wait ten seconds. "
        "Then unplug and reconnect the HDMI cable."
    )
    try:
        phys = backend.physical_address()
        logical = backend.logical_addresses()
    except Denied:
        return None, Check(
            "cec_address", title, F, "Permission denied by the CEC service.", "Restart the PC."
        )
    except NoDevice:
        return None, Check(
            "cec_address", title, F, "SteamOS's CEC service has no adapter.",
            "Restart the PC with the TV on. If this repeats, update SteamOS.",
        )
    except CecError as exc:
        return None, Check("cec_address", title, U, f"Could not read it: {exc}", fix)
    if not valid_phys(phys):
        return phys, Check("cec_address", title, F, f"Not valid: {format_phys(phys)}", fix)
    if not logical:
        return phys, Check(
            "cec_address", title, F,
            f"{format_phys(phys)}, but the TV network gave the PC no device number.", fix,
        )
    return phys, Check("cec_address", title, P, f"{format_phys(phys)}, device {logical[0]}")


def _tv(backend: Backend, label: str, address: Status) -> Check:
    title = "TV"
    if address is not P:
        seen = f"{label} is connected. " if label else ""
        return Check("tv", title, U, f"{seen}CEC needs a valid address first.")
    fix = (
        "Turn on HDMI-CEC in the TV's settings. Samsung calls it Anynet+ (HDMI-CEC). "
        "Then unplug the TV from power for a minute."
    )
    try:
        if not backend.tv_present():
            return Check("tv", title, F, f"{label or 'The TV'} does not answer over CEC.", fix)
        name = label or backend.tv_name() or "Unnamed TV"
        power = backend.tv_power()
    except CecError as exc:
        return Check("tv", title, U, f"Could not ask the TV: {exc}", fix)
    if power is None:
        return Check(
            "tv", title, P, f"{name} is there, but does not say whether it is on or off. "
            "The live test matters more for this TV.",
        )
    return Check("tv", title, P, f"{name} answers over CEC")


def _native(state: NativeState) -> Check:
    title = "SteamOS's own CEC settings"
    if not state.running:
        return Check(
            "native", title, F, "SteamOS's CEC service is not running.",
            "Update SteamOS, then restart. This app works through that service.",
        )

    def word(value: bool | None) -> str:
        return "not reported" if value is None else "on" if value else "off"

    detail = (
        f"TV on at wake: {word(state.wake_tv)}. TV off at sleep: {word(state.suspend_tv)}. "
        f"PC sleeps when the TV turns off: {word(state.allow_standby)}."
    )
    if state.out_of_step:
        return Check(
            "native", title, F, detail + " The settings screen shows something different.",
            "This is a known SteamOS bug. Use Install or Repair, or switch the option off and on "
            "in Settings > Power > HDMI CEC.",
        )
    return Check("native", title, P, detail)


def _conflicts(host: Host) -> Check:
    others = host.other_cec_services()
    if others:
        return Check(
            "conflicts", "Other TV control tools", F, "Installed: " + ", ".join(others),
            "Uninstall that project first, using its own uninstaller. Two tools would send "
            "competing commands.",
        )
    return Check("conflicts", "Other TV control tools", P, "None found")


def _controller(pads: list[UsbDevice]) -> Check:
    title = "Controller"
    if not pads:
        return Check(
            "controller", title, F, "No USB controller or puck found.",
            "Plug the puck into a USB port on the PC itself. A controller connected by Bluetooth "
            "is not covered by this check.",
        )
    text = "; ".join(f"{p.label} ({p.usb_id}, port {p.name})" for p in pads)
    if any(p.usb_id == "28de:1304" for p in pads):
        return Check("controller", title, P, text)
    return Check(
        "controller", title, U, f"Found something other than the 2026 puck: {text}",
        "If you use the 2026 Steam Controller, check that its puck is plugged in.",
    )


def wake_target(pads: list[UsbDevice]) -> UsbDevice | None:
    """The device that should wake the PC: the puck first, then any other known one."""
    order = ["28de:1304", "28de:1305", "28de:1142", "28de:1302", "28de:1102"]
    known = sorted((p for p in pads if p.known), key=lambda p: order.index(p.usb_id))
    return known[0] if known else (pads[0] if pads else None)


def _usb_wake(pads: list[UsbDevice]) -> Check:
    title = "Controller can wake the PC"
    target = wake_target(pads)
    if target is None:
        return Check("usb_wake", title, U, "Needs a controller first.")
    hubs = ", ".join(f"{n} {w or 'not supported'}" for n, w in target.hubs) or "none"
    detail = (
        f"{target.label}: {target.wakeup or 'not supported'}. "
        f"USB controller {target.pci or 'unknown'}: {target.pci_wakeup or 'not reported'}. "
        f"Hubs (for information): {hubs}."
    )
    if target.wakeup is None:
        return Check(
            "usb_wake", title, F, detail, "Try another USB port, directly on the PC."
        )
    if target.wakeup == "disabled" or target.pci_wakeup == "disabled":
        return Check(
            "usb_wake", title, F, detail,
            "Use Install. It adds one rule and asks for your password.",
        )
    if target.pci_wakeup is None:
        return Check("usb_wake", title, U, detail, "The sleep test decides.")
    return Check("usb_wake", title, P, detail)


def _sleep(host: Host) -> Check:
    states, modes, chosen = host.sleep_modes()
    if not states:
        return Check("sleep", "Sleep modes", U, "Could not read them.")
    if "mem" not in states:
        return Check(
            "sleep", "Sleep modes", F, "This PC does not offer sleep.",
            "Look for a sleep or S3 option in the BIOS.",
        )
    names = {"deep": "deep sleep (S3)", "s2idle": "light sleep (s2idle)", "shallow": "standby"}
    listed = ", ".join(names.get(m, m) for m in modes) or "standard sleep"
    using = f" Using {names.get(chosen, chosen)}." if chosen else ""
    return Check("sleep", "Sleep modes", P, f"Available: {listed}.{using}")


def _modes(host: Host, phys: int | None) -> Check:
    display = host.tv(phys)
    if display is None or not display.info.modes:
        return Check(
            "modes", "Display modes", U, "The TV did not report its modes.",
            "Turn the TV on and set its input to the PC.",
        )
    best = display.info.best()
    size = (best.width, best.height) if best else (0, 0)
    rates = sorted(
        {m.hz for m in display.info.modes if (m.width, m.height) == size and not m.interlaced},
        reverse=True,
    )
    text = f"{size[0]}x{size[1]} at {', '.join(map(str, rates))} Hz"
    faster = [m for m in display.info.modes if rates and m.hz > rates[0] and not m.interlaced]
    if faster:
        top = max(faster, key=lambda m: (m.hz, m.width * m.height))
        text += f". Fastest: {top}"
    return Check("modes", "Display modes", P, f"The TV reports {text}. Nothing higher is claimed.")
