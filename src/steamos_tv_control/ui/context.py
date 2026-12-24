"""Everything the window needs, wired either to the real PC or to a simulation."""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .. import __version__
from ..agent import EngineFactory, real_engine
from ..cec import Backend, CecdBackend
from ..checks import Diagnosis, diagnose
from ..host import Host
from ..installer import Installer
from ..livetest import LiveTest
from ..native import Native, SteamOsNative
from ..sim import SCENARIOS, SimLiveTest, scenario, sim_root_run
from ..store import Paths, Profile, Settings, load_profile, save_profile
from ..updater import Fetcher, HttpsFetcher
from ..verdict import Verdict, decide


@dataclass
class Context:
    paths: Paths
    host: Host
    backend: Backend
    native: Native
    installer: Installer
    make_engine: EngineFactory
    fetcher: Fetcher
    test: LiveTest
    simulated: str = ""
    diagnosis: Diagnosis | None = None
    profile: Profile | None = None
    install_problems: list[str] = field(default_factory=list)

    def app_file(self) -> Path | None:
        """The AppImage this process was started from, if any."""
        name = os.environ.get("APPIMAGE")
        if name:
            return Path(name)
        if self.simulated:
            stand_in = self.paths.data.parent / "app.AppImage"
            stand_in.parent.mkdir(parents=True, exist_ok=True)
            stand_in.write_text("#!/bin/sh\n")
            return stand_in
        return None

    def settings(self) -> Settings:
        return Settings.load(self.paths.settings)

    def run_checks(self, tell: Callable[[str], None]) -> Diagnosis:
        diag = diagnose(self.host, self.backend, self.native, tell)
        self.diagnosis = diag
        if diag.tv_key:
            self.profile = load_profile(self.paths, diag.tv_key) or Profile(
                diag.tv_key, diag.tv_label
            )
        else:
            self.profile = None
        self.save()
        return diag

    def verdict(self) -> Verdict:
        return decide(self.diagnosis, self.profile.answers if self.profile else {})

    def answer(self, key: str, value: bool | None) -> None:
        if self.profile is None:
            self.profile = Profile("unknown-tv", "Unknown TV")
        self.profile.answers[key] = value
        self.profile.tested_at = time.strftime("%Y-%m-%d %H:%M")
        self.save()

    def save(self) -> None:
        if self.profile is None or self.diagnosis is None:
            return
        verdict = self.verdict()
        self.profile.verdict, self.profile.reason = verdict.result, verdict.reason
        self.profile.app_version = __version__
        self.profile.checks = [
            {"id": c.id, "status": str(c.status), "detail": c.detail} for c in self.diagnosis.checks
        ]
        save_profile(self.paths, self.profile)


def real_context() -> Context:
    paths = Paths.for_user()
    host = Host(user_units=paths.units)
    backend, native = CecdBackend(), SteamOsNative()
    make = real_engine(paths)
    return Context(
        paths, host, backend, native, Installer(paths, host, native), make, HttpsFetcher(),
        LiveTest(backend, paths, make),
    )


def sim_context(name: str, folder: Path | None = None) -> Context:
    folder = folder or Path(tempfile.mkdtemp(prefix="stc-sim-"))
    world = scenario(name, folder / "root")
    home = folder / "home"
    paths = Paths.for_user({"HOME": str(home), "XDG_RUNTIME_DIR": str(folder / "run")})
    host = Host(world.root, paths.units)
    installer = Installer(paths, host, world.native, world.systemctl, sim_root_run(world.root))

    def pause(seconds: float) -> None:
        world.tv.sleep(seconds)
        time.sleep(min(seconds, 0.15))

    test = SimLiveTest(world.tv, paths, world.engine, sleep=pause, use_logind=False)
    return Context(
        paths, host, world.tv, world.native, installer, world.engine, HttpsFetcher(), test,
        simulated=SCENARIOS[name],
    )
