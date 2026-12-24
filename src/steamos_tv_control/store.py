"""Where things live, safe file writing, settings and TV profiles."""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from . import APP_ID
from .engine import Policy


@dataclass(frozen=True)
class Paths:
    data: Path
    units: Path
    applications: Path
    icons: Path
    runtime: Path

    @classmethod
    def for_user(cls, env: dict[str, str] | None = None) -> Paths:
        env = dict(os.environ) if env is None else env
        home = Path(env.get("HOME") or Path.home())
        share = Path(env.get("XDG_DATA_HOME") or home / ".local/share")
        config = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
        runtime = env.get("XDG_RUNTIME_DIR")
        return cls(
            data=share / APP_ID,
            units=config / "systemd/user",
            applications=share / "applications",
            icons=share / "icons/hicolor/scalable/apps",
            runtime=Path(runtime) if runtime else share / APP_ID,
        )

    @property
    def settings(self) -> Path:
        return self.data / "settings.json"

    @property
    def profiles(self) -> Path:
        return self.data / "profiles"

    @property
    def events(self) -> Path:
        return self.data / "events.json"

    @property
    def log(self) -> Path:
        return self.data / "agent.log"

    @property
    def app_log(self) -> Path:
        return self.data / "app.log"

    @property
    def install_record(self) -> Path:
        return self.data / "install.json"

    @property
    def launcher(self) -> Path:
        return self.data / "launcher.sh"

    @property
    def unit(self) -> Path:
        return self.units / f"{APP_ID}.service"

    @property
    def desktop(self) -> Path:
        return self.applications / f"{APP_ID}.desktop"

    @property
    def icon(self) -> Path:
        return self.icons / f"{APP_ID}.svg"

    @property
    def lock(self) -> Path:
        return self.runtime / f"{APP_ID}.lock"


def write_atomic(path: Path, data: bytes | str, mode: int = 0o644) -> None:
    """Replace a file in one step, so an interruption leaves the old one intact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = data.encode() if isinstance(data, str) else data
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    sync_dir(path.parent)


def sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def write_json(path: Path, value: dict[str, Any]) -> None:
    write_atomic(path, json.dumps(value, indent=2, sort_keys=True) + "\n")


@dataclass
class Settings:
    off_on_sleep: bool = True
    off_on_shutdown: bool = True
    on_at_wake: bool = True
    prereleases: bool = False

    @classmethod
    def load(cls, path: Path) -> Settings:
        raw = read_json(path)
        good = {f.name: raw[f.name] for f in fields(cls) if isinstance(raw.get(f.name), bool)}
        return cls(**good)

    def save(self, path: Path) -> None:
        write_json(path, asdict(self))

    def policy(self) -> Policy:
        return Policy(
            off_on_sleep=self.off_on_sleep,
            off_on_shutdown=self.off_on_shutdown,
            on_at_wake=self.on_at_wake,
        )


@dataclass
class Profile:
    """Everything learned about one TV model."""

    key: str
    label: str
    checks: list[dict[str, str]] = field(default_factory=list)
    answers: dict[str, bool | None] = field(default_factory=dict)
    sleep_handler: str = ""  # who turned the TV off in the sleep test: "native" or "sent"
    wake_outcome: str = ""
    verdict: str = ""
    reason: str = ""
    tested_at: str = ""
    app_version: str = ""

    @property
    def sleep_method(self) -> str:
        """Replace SteamOS's own standby only where it failed and a direct one worked."""
        if (
            self.sleep_handler == "native"
            and self.answers.get("sleep_off") is False
            and self.answers.get("off") is True
        ):
            return "app"
        return "native"


def _profile_path(paths: Paths, key: str) -> Path:
    safe = re.sub(r"[^a-z0-9-]", "-", key.lower())[:80] or "unknown"
    return paths.profiles / f"{safe}.json"


def load_profile(paths: Paths, key: str) -> Profile | None:
    raw = read_json(_profile_path(paths, key))
    if not raw:
        return None
    names = {f.name for f in fields(Profile)}
    try:
        return Profile(**{k: v for k, v in raw.items() if k in names})
    except TypeError:
        return None


def save_profile(paths: Paths, profile: Profile) -> None:
    write_json(_profile_path(paths, profile.key), asdict(profile))


def all_profiles(paths: Paths) -> list[Profile]:
    found = [load_profile(paths, p.stem) for p in sorted(paths.profiles.glob("*.json"))]
    return [p for p in found if p]


def add_event(paths: Paths, event: dict[str, Any], keep: int = 40) -> None:
    events = read_json(paths.events).get("events", [])
    if not isinstance(events, list):
        events = []
    write_json(paths.events, {"events": [*events, event][-keep:]})


def load_events(paths: Paths) -> list[dict[str, Any]]:
    events = read_json(paths.events).get("events", [])
    return [e for e in events if isinstance(e, dict)] if isinstance(events, list) else []
