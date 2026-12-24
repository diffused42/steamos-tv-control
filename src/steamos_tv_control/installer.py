"""Install, repair and uninstall. Every change is listed before it is made."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

from . import APP_ID, APP_NAME, __version__, rootsteps
from .checks import Diagnosis, Status, wake_target
from .host import Host, run_host
from .native import Native, NativeState
from .store import Paths, Settings, read_json, write_atomic, write_json
from .versions import VersionStore

Systemctl = Callable[[list[str]], int]
RootRun = Callable[[str, str, str], None]


class InstallError(Exception):
    pass


@dataclass(frozen=True)
class Change:
    what: str
    detail: str
    admin: bool = False


@dataclass
class Plan:
    changes: list[Change] = field(default_factory=list)
    blocked: str = ""
    note: str = ""
    native: tuple[bool, bool] | None = None  # wanted (wake_tv, suspend_tv)
    sleep_method: str = "native"
    root: tuple[str, str] | None = None  # (USB id, PCI address or "none")


def _asset(name: str) -> str:
    return (files("steamos_tv_control") / "assets" / name).read_text("utf-8")


def _quote(path: Path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def unit_text(paths: Paths) -> str:
    return f"""# Managed by {APP_NAME}
[Unit]
Description={APP_NAME}: turns the TV off and on with the PC
After=cecd.service
ConditionPathExists={str(paths.launcher).replace("%", "%%")}

[Service]
ExecStart={_quote(paths.launcher)} --agent
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
"""


def desktop_text(paths: Paths) -> str:
    return f"""[Desktop Entry]
# Managed by {APP_NAME}
Type=Application
Name={APP_NAME}
Comment=Turn the TV on and off with this PC
Exec={_quote(paths.launcher)}
Icon={APP_ID}
Terminal=false
Categories=Settings;Utility;
"""


def user_systemctl(args: list[str]) -> int:
    return run_host(["systemctl", "--user", *args], 30).returncode


class Installer:
    def __init__(
        self,
        paths: Paths,
        host: Host,
        native: Native,
        systemctl: Systemctl = user_systemctl,
        root_run: RootRun = rootsteps.run,
    ) -> None:
        self.paths = paths
        self.host = host
        self.native = native
        self.systemctl = systemctl
        self.root_run = root_run
        self.store = VersionStore(paths)

    # --- state ---------------------------------------------------------------------------

    @property
    def record(self) -> dict[str, Any]:
        return read_json(self.paths.install_record)

    @property
    def installed(self) -> bool:
        return bool(self.record)

    def _files(self) -> list[tuple[Path, str, int, str]]:
        return [
            (self.paths.launcher, _asset("launcher.sh"), 0o755, "Starter script"),
            (self.paths.desktop, desktop_text(self.paths), 0o644, "Menu entry"),
            (self.paths.icon, _asset("icon.svg"), 0o644, "Icon"),
            (self.paths.unit, unit_text(self.paths), 0o644, "Background service"),
        ]

    def problems(self) -> list[str]:
        """What a SteamOS update, a bug or an edit has undone since installation."""
        record = self.record
        if not record:
            return []
        found = []
        for path, text, _, label in self._files():
            try:
                same = path.read_text("utf-8") == text
            except OSError:
                found.append(f"{label} is missing.")
                continue
            if not same:
                found.append(f"{label} has changed.")
        if self.systemctl(["is-enabled", "--quiet", self.paths.unit.name]):
            found.append("The background service will not start by itself.")
        elif self.systemctl(["is-active", "--quiet", self.paths.unit.name]):
            found.append("The background service is not running.")
        wanted = record.get("native_set")
        if isinstance(wanted, list) and len(wanted) == 2:
            state = self.native.read()
            if not state.running:
                found.append("SteamOS's CEC service is not running.")
            elif [state.wake_tv, state.suspend_tv] != wanted or state.out_of_step:
                found.append("SteamOS's CEC settings have changed.")
        if record.get("root") and not (self.host.root / rootsteps.RULE_PATH[1:]).is_file():
            found.append("The controller wake rule is missing.")
        return found

    # --- install and repair ----------------------------------------------------------------

    def plan(self, diag: Diagnosis, sleep_method: str = "native") -> Plan:
        plan = Plan()
        for check_id in ("conflicts", "cec_device"):
            check = diag.get(check_id)
            if check.status is Status.FAIL:
                plan.blocked = f"{check.detail} {check.fix}"
                return plan
        state = self.native.read()
        if not state.running:
            plan.blocked = "SteamOS's CEC service is not running. Update SteamOS and restart first."
            return plan
        add = plan.changes.append
        if self.store.current != __version__:
            add(Change(f"Store app version {__version__}", str(self.store.app(__version__))))
        for path, text, _, label in self._files():
            if not path.is_file():
                add(Change(f"Add: {label.lower()}", str(path)))
            elif path.read_text("utf-8", "replace") != text:
                add(Change(f"Replace: {label.lower()} (the old one is backed up)", str(path)))
        if self.systemctl(["is-enabled", "--quiet", self.paths.unit.name]):
            add(Change("Start the background service now and at login", self.paths.unit.name))
        elif self.systemctl(["is-active", "--quiet", self.paths.unit.name]):
            add(Change("Start the background service", self.paths.unit.name))
        self._plan_native(plan, state, sleep_method)
        self._plan_root(plan)
        return plan

    def _plan_native(self, plan: Plan, state: NativeState, sleep_method: str) -> None:
        if not state.control:
            return
        plan.sleep_method = sleep_method
        wake, suspend = self.wanted_native(True, sleep_method != "app")
        if state.control == "HdmiCec1":
            suspend = bool(state.suspend_tv)  # this version of SteamOS has no such option
        plan.native = (wake, suspend)
        word = {True: "on", False: "off", None: "not reported"}
        for label, now, want in (
            ("SteamOS setting: turn the TV on at wake", state.wake_tv, wake),
            ("SteamOS setting: turn the TV off at sleep", state.suspend_tv, suspend),
        ):
            if now != want:
                plan.changes.append(Change(label, f"{word[now]} -> {word[want]}"))
        if sleep_method == "app" and state.suspend_tv:
            plan.note = (
                "SteamOS's own command did not turn your TV off in the test, but a direct one did. "
                "This app will send it instead, so SteamOS's option is switched off."
            )
        if state.out_of_step and (state.wake_tv, state.suspend_tv) == plan.native:
            plan.changes.append(
                Change("SteamOS CEC settings", "Set again, so the settings screen matches")
            )

    def _plan_root(self, plan: Plan) -> None:
        target = wake_target(self.host.controllers())
        saved = self.record.get("root")
        if target and target.wakeup is not None and "disabled" in (
            target.wakeup, target.pci_wakeup
        ):
            plan.root = (target.usb_id, target.pci if target.pci_wakeup == "disabled" else "none")
        elif saved and not (self.host.root / rootsteps.RULE_PATH[1:]).is_file():
            plan.root = (str(saved[0]), str(saved[1]))
        if plan.root:
            if self.host.has_password() is False:
                plan.note = (
                    "The controller step needs an admin password, and you have not set one. In "
                    "Desktop Mode, open Konsole, type passwd and press Enter, then come back. "
                    + plan.note
                ).strip()
            plan.changes += [
                Change("Let the controller wake the PC", rootsteps.RULE_PATH, admin=True),
                Change("Keep that rule after SteamOS updates", rootsteps.KEEP_PATH, admin=True),
            ]

    def _write(self, record: dict[str, Any], path: Path, text: str, mode: int) -> None:
        backups: dict[str, str] = record.setdefault("backups", {})
        ours: list[str] = record.setdefault("files", [])
        if path.is_file() and str(path) not in ours:
            saved = self.paths.data / "backup" / path.name
            write_atomic(saved, path.read_bytes(), path.stat().st_mode & 0o777)
            backups[str(path)] = str(saved)
        if str(path) not in ours:
            ours.append(str(path))
        write_json(self.paths.install_record, record)
        write_atomic(path, text, mode)

    def apply(self, plan: Plan, app_file: Path | None) -> list[str]:
        """Make the planned changes. Returns warnings for steps that were not completed."""
        if plan.blocked:
            raise InstallError(plan.blocked)
        stored = self.store.current == __version__ and self.store.app(__version__).is_file()
        if not stored and (app_file is None or not app_file.is_file()):
            raise InstallError("Start the downloaded AppImage itself to install it.")
        warnings: list[str] = []
        record = self.record
        if not record:
            record = {"version": 1}
            state = self.native.read()
            if state.control:
                record["native_before"] = [state.wake_tv, state.suspend_tv]
            write_json(self.paths.install_record, record)
        if not stored and app_file is not None:
            self._store_self(app_file)
        if not self.paths.settings.is_file():
            Settings().save(self.paths.settings)
        for path, text, mode, _ in self._files():
            self._write(record, path, text, mode)
        if plan.native:
            state = self.native.write(*plan.native)
            record["native_set"] = list(plan.native)
            record["sleep_method"] = plan.sleep_method
            write_json(self.paths.install_record, record)
            if (state.wake_tv, state.suspend_tv) != plan.native:
                warnings.append(
                    "SteamOS did not accept its CEC settings. Set them in Settings > Power > "
                    "HDMI CEC. The background service covers the gap meanwhile."
                )
        self.systemctl(["daemon-reload"])
        if self.systemctl(["enable", self.paths.unit.name]):
            warnings.append("The background service could not be set to start by itself.")
        if self.systemctl(["restart", self.paths.unit.name]):
            warnings.append("The background service could not be started.")
        if plan.root:
            try:
                self.root_run("install", *plan.root)
                record["root"] = list(plan.root)
                write_json(self.paths.install_record, record)
            except rootsteps.RootStepError as exc:
                warnings.append(f"Controller wake was not set up. {exc}")
        return warnings

    def wanted_native(self, wake_tv: bool, suspend_tv: bool) -> tuple[bool, bool]:
        """Never leave SteamOS doing something the person switched off in this app."""
        settings = Settings.load(self.paths.settings)
        return wake_tv and settings.on_at_wake, suspend_tv and settings.off_on_sleep

    def match_native(self) -> None:
        """Bring SteamOS's own settings in line after a switch in this app was changed."""
        record = self.record
        if "native_set" not in record:
            return
        wanted = self.wanted_native(True, record.get("sleep_method") != "app")
        self.native.write(*wanted)
        record["native_set"] = list(wanted)
        write_json(self.paths.install_record, record)

    def _store_self(self, app_file: Path) -> None:
        first = not self.store.current
        if not self.store.app(__version__).is_file():
            self.store.add_file(app_file, __version__)
        if first:
            write_atomic(self.paths.data / "last_good", __version__ + "\n")
            write_atomic(self.paths.data / "current", __version__ + "\n")
        else:
            # This very version is open and working, so it counts as proven.
            self.store.activate_new(__version__)
            self.store.confirm(__version__)

    def refresh_files(self) -> None:
        """After an update has proved itself: bring the service and starter up to date."""
        record = self.record
        if not record:
            return
        for path, text, mode, _ in self._files():
            self._write(record, path, text, mode)
        self.restart_service()

    def restart_service(self) -> None:
        self.systemctl(["daemon-reload"])
        self.systemctl(["restart", self.paths.unit.name])

    # --- uninstall -------------------------------------------------------------------------

    def uninstall_preview(self) -> list[Change]:
        record = self.record
        out = [Change("Stop and remove the background service", self.paths.unit.name)]
        backups = record.get("backups", {})
        for path in record.get("files", []):
            verb = "Restore the earlier" if path in backups else "Remove"
            out.append(Change(f"{verb} file", path))
        before, was_set = record.get("native_before"), record.get("native_set")
        if before and was_set and before != was_set:
            word = {True: "on", False: "off", None: "not reported"}
            out.append(
                Change(
                    "Restore SteamOS's CEC settings",
                    f"TV on at wake: {word[before[0]]}. TV off at sleep: {word[before[1]]}.",
                )
            )
        if record.get("root"):
            out.append(Change("Remove the controller wake rule", rootsteps.RULE_PATH, admin=True))
        out.append(Change("Remove stored app versions and settings", str(self.paths.data)))
        return out

    def uninstall(self, keep_profiles: bool = False) -> list[str]:
        """Restore the previous state. If the admin step fails, nothing else is removed."""
        record = self.record
        warnings: list[str] = []
        if record.get("root"):
            try:
                self.root_run("uninstall", "none", "none")
            except rootsteps.RootStepError as exc:
                raise InstallError(f"Nothing was removed. {exc}") from exc
            record.pop("root")
            write_json(self.paths.install_record, record)
        self.systemctl(["disable", "--now", self.paths.unit.name])
        before, was_set = record.get("native_before"), record.get("native_set")
        if before and was_set and before != was_set:
            state = self.native.read()
            # Leave settings alone if the person has changed them since.
            if [state.wake_tv, state.suspend_tv] == was_set:
                want = (bool(before[0]), bool(before[1]))
                after = self.native.write(*want)
                if (after.wake_tv, after.suspend_tv) != want:
                    warnings.append("SteamOS's CEC settings could not be put back.")
        backups = record.get("backups", {})
        for name in record.get("files", []):
            path = Path(name)
            saved = backups.get(name)
            if saved and Path(saved).is_file():
                shutil.copy2(saved, path)
            else:
                path.unlink(missing_ok=True)
        self.systemctl(["daemon-reload"])
        for item in list(self.paths.data.glob("*")) + list(self.paths.data.glob(".[!.]*")):
            if keep_profiles and item == self.paths.profiles:
                continue
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)
        if not any(self.paths.data.iterdir()):
            self.paths.data.rmdir()
        return warnings
