"""Checks of the built AppImage. CI sets STC_APP; without it there is nothing to test here."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from steamos_tv_control import __version__
from steamos_tv_control.installer import _asset
from steamos_tv_control.store import write_atomic
from steamos_tv_control.updater import UpdateError, run_self_check
from steamos_tv_control.versions import VersionStore

APP = os.environ.get("STC_APP", "")
pytestmark = pytest.mark.skipif(not APP, reason="needs the built AppImage (STC_APP)")


def test_passes_the_updaters_own_check():
    run_self_check(Path(APP), __version__)
    with pytest.raises(UpdateError):
        run_self_check(Path(APP), "9.9.9")


@pytest.mark.parametrize("damage", ["truncated", "crashes"])
def test_broken_update_falls_back_to_the_real_app(paths, tmp_path, damage):
    store = VersionStore(paths)
    store.add_file(Path(APP), __version__)
    for name in ("current", "last_good"):
        write_atomic(paths.data / name, __version__ + "\n")
    write_atomic(paths.launcher, _asset("launcher.sh"), 0o755)
    bad = tmp_path / "bad"
    if damage == "truncated":
        shutil.copyfile(APP, bad)
        os.truncate(bad, 2_000_000)
    else:
        bad.write_text("#!/bin/sh\nexit 1\n")
    store.add_file(bad, "9.0.0")
    store.activate_new("9.0.0")
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    env["HOME"] = str(tmp_path / "home")
    done = subprocess.run(
        [paths.launcher, "--checks"], env=env, capture_output=True, text=True, timeout=80,
        check=False,
    )
    assert done.returncode == 0 and "SteamOS version" in done.stdout, done.stderr
    assert store.current == store.last_good == __version__
    assert [s.failed for s in store.list() if s.version == "9.0.0"] == [True]
