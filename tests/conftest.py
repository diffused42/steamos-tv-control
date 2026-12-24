from __future__ import annotations

import os

import pytest

from fakebus import PrivateBus
from steamos_tv_control.store import Paths

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def paths(tmp_path) -> Paths:
    env = {"HOME": str(tmp_path / "home"), "XDG_RUNTIME_DIR": str(tmp_path / "run")}
    return Paths.for_user(env)


@pytest.fixture
def bus(tmp_path, monkeypatch):
    private = PrivateBus(tmp_path)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private.address)
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", private.address)
    yield private
    private.close()
