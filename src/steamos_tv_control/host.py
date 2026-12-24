"""Read-only facts about the PC. Every path hangs off ``root`` so tests can use a fake tree."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import edid as edid_mod
from .cec import KernelDevice, list_kernel_devices, valid_phys

# Services from other CEC projects that would send their own commands.
OTHER_PROJECT_UNITS = (
    "etc/systemd/system/cec-sleep.service",
    "etc/systemd/system/cec-wake.service",
    "etc/systemd/system/cec-power.service",
    "etc/systemd/system/cec-controller.service",
    "etc/systemd/system/steamos-cec-before-sleep.service",
    "etc/systemd/system/steamos-cec-resume-wake.service",
)

KNOWN_USB = {
    "28de:1304": "Steam Controller (2026) puck",
    "28de:1302": "Steam Controller (2026) by USB cable",
    "28de:1305": "Steam Machine built-in controller receiver",
    "28de:1142": "Steam Controller (2015) receiver",
    "28de:1102": "Steam Controller (2015) by USB cable",
}


def clean_env() -> dict[str, str]:
    """Environment for host programs, without the libraries bundled in the AppImage."""
    env = dict(os.environ)
    for key in list(env):
        if key.endswith("_ORIG"):
            env[key[:-5]] = env.pop(key)
        elif key.startswith(("QT_", "PYTHON", "_PYI_", "_MEIPASS")):
            env.pop(key)
    if "LD_LIBRARY_PATH_ORIG" not in os.environ:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def run_host(
    args: list[str], timeout: float = 15.0, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a program from SteamOS. A missing program becomes exit code 127."""
    path = shutil.which(args[0])
    if path is None:
        return subprocess.CompletedProcess(args, 127, "", f"{args[0]} not found")
    try:
        return subprocess.run(
            [path, *args[1:]],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=clean_env(),
            input=input_text,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", "timed out")


@dataclass
class UsbDevice:
    name: str  # kernel name such as 1-5.2
    usb_id: str
    label: str
    wakeup: str | None  # "enabled", "disabled", or None when unsupported
    hubs: list[tuple[str, str | None]] = field(default_factory=list)
    pci: str = ""
    pci_wakeup: str | None = None

    @property
    def known(self) -> bool:
        return self.usb_id in KNOWN_USB


@dataclass
class Display:
    connector: str
    info: edid_mod.Edid


class Host:
    def __init__(self, root: Path = Path("/"), user_units: Path | None = None) -> None:
        self.root = root
        self.user_units = user_units

    def _read(self, rel: str) -> str | None:
        try:
            return (self.root / rel).read_text("utf-8", "replace").strip()
        except OSError:
            return None

    def os_release(self) -> dict[str, str]:
        text = self._read("etc/os-release") or self._read("usr/lib/os-release") or ""
        pairs = (line.split("=", 1) for line in text.splitlines() if "=" in line)
        return {k.strip(): v.strip().strip("\"'") for k, v in pairs}

    def kernel(self) -> str:
        return self._read("proc/sys/kernel/osrelease") or ""

    def gpus(self) -> list[tuple[str, str, str]]:
        """(PCI id, driver, name) for each graphics card."""
        found: list[tuple[str, str, str]] = []
        for card in sorted((self.root / "sys/class/drm").glob("card*")):
            if not re.fullmatch(r"card\d+", card.name):
                continue
            uevent = self._read(f"sys/class/drm/{card.name}/device/uevent") or ""
            props = dict(line.split("=", 1) for line in uevent.splitlines() if "=" in line)
            pci = props.get("PCI_ID", "").lower()
            found.append((pci, props.get("DRIVER", ""), self._pci_name(pci)))
        return found

    def _pci_name(self, pci: str) -> str:
        vendor, _, device = pci.partition(":")
        if not device:
            return ""
        try:
            with (self.root / "usr/share/hwdata/pci.ids").open("r", errors="replace") as fh:
                inside = False
                for line in fh:
                    if line.startswith("#") or not line.strip():
                        continue
                    if not line.startswith("\t"):
                        inside = line.lower().startswith(vendor)
                    elif inside and line.lower().startswith(f"\t{device} "):
                        return line.strip()[len(device) :].strip()
        except OSError:
            pass
        return ""

    def cec_devices(self) -> list[KernelDevice]:
        return list_kernel_devices(self.root / "dev")

    def displays(self) -> list[Display]:
        found = []
        for conn in sorted((self.root / "sys/class/drm").glob("card*-*")):
            if self._read(f"sys/class/drm/{conn.name}/status") != "connected":
                continue
            try:
                info = edid_mod.parse((conn / "edid").read_bytes())
            except OSError:
                info = None
            if info:
                found.append(Display(conn.name.split("-", 1)[1], info))
        return found

    def tv(self, physical: int | None = None) -> Display | None:
        """The display with this CEC address, or the only one that has any address."""
        shown = self.displays()
        if valid_phys(physical):
            exact = [d for d in shown if d.info.physical == physical]
            if len(exact) == 1:
                return exact[0]
        hdmi = [d for d in shown if valid_phys(d.info.physical)]
        if len(hdmi) == 1:
            return hdmi[0]
        return shown[0] if len(shown) == 1 else None

    def controllers(self) -> list[UsbDevice]:
        """Known Valve devices, plus the USB parent of anything Linux treats as a gamepad."""
        base = self.root / "sys/bus/usb/devices"
        wanted: dict[str, Path] = {}
        for dev in sorted(base.glob("*")):
            if ":" in dev.name or not (dev / "idVendor").is_file():
                continue
            if self._usb_id(dev) in KNOWN_USB:
                wanted[dev.name] = dev.resolve()
        for js in sorted((self.root / "sys/class/input").glob("js*")):
            node = js.resolve()
            while node != node.parent and not (node / "idVendor").is_file():
                node = node.parent
            if (node / "idVendor").is_file():
                wanted.setdefault(node.name, node)
        return [self._usb_device(node) for node in wanted.values()]

    @staticmethod
    def _file(path: Path) -> str | None:
        try:
            return path.read_text("utf-8", "replace").strip()
        except OSError:
            return None

    def _usb_id(self, dev: Path) -> str:
        return f"{self._file(dev / 'idVendor')}:{self._file(dev / 'idProduct')}".lower()

    def _usb_device(self, dev: Path) -> UsbDevice:
        usb_id = self._usb_id(dev)
        product = self._file(dev / "product") or "Unnamed controller"
        out = UsbDevice(
            dev.name, usb_id, KNOWN_USB.get(usb_id, product), self._wakeup(dev)
        )
        node = dev.parent
        while node != node.parent:
            if (node / "idVendor").is_file():
                out.hubs.append((node.name, self._wakeup(node)))
            elif re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", node.name):
                out.pci, out.pci_wakeup = node.name, self._wakeup(node)
                break
            node = node.parent
        return out

    def _wakeup(self, dev: Path) -> str | None:
        value = self._file(dev / "power/wakeup")
        return value if value in ("enabled", "disabled") else None

    def sleep_modes(self) -> tuple[list[str], list[str], str]:
        """(states, memory sleep modes, selected mode)"""
        states = (self._read("sys/power/state") or "").split()
        modes = (self._read("sys/power/mem_sleep") or "").split()
        chosen = next((m.strip("[]") for m in modes if m.startswith("[")), "")
        return states, [m.strip("[]") for m in modes], chosen

    def other_cec_services(self) -> list[str]:
        found = [Path(p).name for p in OTHER_PROJECT_UNITS if (self.root / p).is_file()]
        if self.user_units:
            found += sorted(p.name for p in self.user_units.glob("steamos-cec-*.service"))
        return found

    def has_password(self) -> bool | None:
        """Whether this user has a login password, or None if SteamOS will not say."""
        parts = run_host(["passwd", "-S"], 5).stdout.split()
        if len(parts) < 2:
            return None
        return parts[1] in ("P", "PS")
