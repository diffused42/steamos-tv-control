#!/usr/bin/env python3
"""Drive the packaged app like a person with only a keyboard, then check what it did.

Usage: smoke.py APPIMAGE [SCREENSHOT_FOLDER]. Needs X (or xvfb-run) and xdotool. Uses only the
standard library, so it also runs in a bare container.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

app = str(Path(sys.argv[1]).resolve())
shots = Path(sys.argv[2]) if len(sys.argv) > 2 else None


def xdo(*args):
    return subprocess.run(
        ["xdotool", *args], capture_output=True, text=True, check=False
    ).stdout.strip()


def wait(what, test, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := test():
            print("ok:", what, flush=True)
            return found
        time.sleep(0.2)
    shot("failed")
    sys.exit(f"FAILED: {what}")


def shot(name):
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
        subprocess.run(["import", "-window", "root", shots / f"{name}.png"], check=False)


def key(*names):
    for name in names:
        xdo("key", "--clearmodifiers", name)
        time.sleep(0.5)


tmp = Path(tempfile.mkdtemp(prefix="stc-smoke-"))
env = {**os.environ, "TMPDIR": str(tmp), "HOME": str(tmp / "realhome")}
(tmp / "realhome").mkdir()
proc = subprocess.Popen([app, "--simulate", "native-off"], env=env)
try:
    wid = wait("window opened", lambda: xdo("search", "--name", "^SteamOS TV Control$"))
    xdo("windowfocus", wid.splitlines()[0])
    time.sleep(2)
    data = next(tmp.glob("stc-sim-*")) / "home/.local/share/steamos-tv-control"

    def profile():
        for path in data.glob("profiles/*.json"):
            return json.loads(path.read_text())
        return {}

    key("Return")  # Run the checks
    wait("checks ran", lambda: len(profile().get("checks", [])) == 11)
    failed = [c["id"] for c in profile()["checks"] if c["status"] == "Fail"]
    if failed != ["usb_wake"]:
        sys.exit(f"FAILED: unexpected check results {failed}")
    time.sleep(1)
    shot("1-checks")
    key("Return", "Return")  # Continue, Start
    for count, action in ((2, 2), (3, 1), (7, 4)):
        time.sleep(4)
        for _ in range(action):  # answer Yes: two steps back from Not sure
            key("shift+Tab", "shift+Tab", "Return")
        wait(f"{count} answers saved", lambda n=count: len(profile().get("answers", {})) == n)
        shot(f"2-test-{count}")
        key("Return")  # start the next step, or open the result
    if profile()["verdict"] != "Compatible" or not all(profile()["answers"].values()):
        sys.exit(f"FAILED: verdict was {profile()['verdict']}")
    print("ok: verdict is Compatible", flush=True)
    time.sleep(1)
    shot("3-result")
    key("Return")  # Set it up
    time.sleep(2)
    shot("4-plan")
    key("Return")  # Install
    wait("installed", lambda: (data / "current").exists() and (data / "launcher.sh").exists())
    root = data.parents[3] / "root"
    wait("wake rule written", lambda: (
        root / "etc/udev/rules.d/90-steamos-tv-control.rules").exists())
    time.sleep(2)
    shot("5-installed")
    if any((tmp / "realhome").rglob("steamos-tv-control*")):
        sys.exit("FAILED: the simulation touched the real home folder")
    if proc.poll() is not None:
        sys.exit("FAILED: the app stopped")
finally:
    proc.terminate()
    proc.wait(20)
print("Interface test passed")
