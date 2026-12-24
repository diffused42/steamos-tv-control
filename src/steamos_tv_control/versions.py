"""Stored app versions: add, activate, confirm, revert, prune."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .store import Paths, read_json, sync_dir, write_atomic, write_json

KEEP = 3
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?")


class VersionError(Exception):
    pass


def sort_key(version: str) -> tuple[int, int, int, int, int]:
    match = _VERSION.fullmatch(version)
    if not match:
        raise VersionError(f"Not a version number: {version!r}")
    major, minor, patch, stage, number = match.groups()
    order = {"a": 0, "b": 1, "rc": 2, None: 3}[stage]
    return int(major), int(minor), int(patch), order, int(number or 0)


def is_prerelease(version: str) -> bool:
    return sort_key(version)[3] < 3


@dataclass(frozen=True)
class Stored:
    version: str
    added: int
    current: bool
    failed: bool


class VersionStore:
    def __init__(self, paths: Paths) -> None:
        self.paths = paths
        self.root = paths.data / "versions"

    def app(self, version: str) -> Path:
        sort_key(version)  # refuses anything that is not a plain version number
        return self.root / version / "app.AppImage"

    def _marker(self, name: str) -> str:
        try:
            value = (self.paths.data / name).read_text("ascii").strip()
            sort_key(value)
        except (OSError, ValueError, VersionError):
            return ""
        return value

    @property
    def current(self) -> str:
        return self._marker("current")

    @property
    def last_good(self) -> str:
        return self._marker("last_good")

    def list(self) -> list[Stored]:
        """Newest version number first."""
        found = []
        for folder in self.root.glob("*"):
            if _VERSION.fullmatch(folder.name) and (folder / "app.AppImage").is_file():
                added = int(read_json(folder / "meta.json").get("added", 0))
                found.append(
                    Stored(
                        folder.name,
                        added,
                        folder.name == self.current,
                        (folder / "failed").exists(),
                    )
                )
        return sorted(found, key=lambda s: sort_key(s.version), reverse=True)

    def staging(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix=".staging-", dir=self.root))

    def clean_staging(self) -> None:
        """Remove what an interrupted update left behind."""
        for folder in self.root.glob(".staging-*"):
            shutil.rmtree(folder, ignore_errors=True)

    def commit(self, staging: Path, version: str) -> None:
        """Move a checked download into place in one step. Does not activate it."""
        target = self.app(version).parent
        os.chmod(staging / "app.AppImage", 0o755)
        write_json(staging / "meta.json", {"added": int(time.time()), "version": version})
        os.chmod(staging, 0o755)
        if target.exists():
            if version in (self.current, self.last_good):
                raise VersionError(f"Version {version} is in use and will not be replaced.")
            shutil.rmtree(target)
        os.rename(staging, target)
        sync_dir(self.root)

    def add_file(self, source: Path, version: str) -> None:
        staging = self.staging()
        try:
            shutil.copyfile(source, staging / "app.AppImage")
            with (staging / "app.AppImage").open("rb") as fh:
                os.fsync(fh.fileno())
            self.commit(staging, version)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    # --- which version runs --------------------------------------------------------------

    def snapshot(self, version: str) -> None:
        """Keep the settings and service file this version was using."""
        folder = self.root / version / "saved"
        if not self.app(version).is_file():
            return
        for source, name in ((self.paths.settings, "settings.json"), (self.paths.unit, "unit")):
            if source.is_file():
                write_atomic(folder / name, source.read_bytes())

    def restore_snapshot(self, version: str) -> bool:
        """Put back this version's settings and service file. True if the service changed."""
        folder = self.root / version / "saved"
        if (folder / "settings.json").is_file():
            write_atomic(self.paths.settings, (folder / "settings.json").read_bytes())
        saved = folder / "unit"
        if (
            saved.is_file()
            and self.paths.unit.is_file()
            and saved.read_bytes() != self.paths.unit.read_bytes()
        ):
            write_atomic(self.paths.unit, saved.read_bytes())
            return True
        return False

    def mark_failed(self, version: str) -> None:
        """Remember that this version did not start, so it is never offered for revert."""
        if self.app(version).is_file():
            write_atomic(self.root / version / "failed", "did not start\n")

    def activate_new(self, version: str) -> None:
        """Make a new version current. It stays unproven until confirm() is called."""
        if not self.app(version).is_file():
            raise VersionError(f"Version {version} is not stored here.")
        if self.current:
            self.snapshot(self.current)
        write_atomic(self.paths.data / "current", version + "\n")

    def confirm(self, version: str) -> bool:
        """Called once the window is open. True if this was the first good start."""
        if version != self.current or version == self.last_good:
            return False
        write_atomic(self.paths.data / "last_good", version + "\n")
        self.prune()
        return True

    def revert(self, version: str) -> bool:
        """Go back to a stored version. Needs no network. True if the service changed."""
        if not self.app(version).is_file():
            raise VersionError(f"Version {version} is not stored here.")
        if (self.root / version / "failed").exists():
            raise VersionError(f"Version {version} did not start last time.")
        if self.current and self.current != version:
            self.snapshot(self.current)
        changed = self.restore_snapshot(version)
        write_atomic(self.paths.data / "last_good", version + "\n")
        write_atomic(self.paths.data / "current", version + "\n")
        return changed

    def prune(self) -> None:
        protected = {self.current, self.last_good}
        stored = self.list()
        others = [s for s in stored if s.version not in protected]
        others.sort(key=lambda s: s.failed)  # drop versions that never worked first
        room = KEEP - (len(stored) - len(others))
        for old in others[max(room, 0) :]:
            shutil.rmtree(self.root / old.version, ignore_errors=True)
