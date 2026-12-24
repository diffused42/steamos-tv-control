"""The exported report. Built from known fields, then scrubbed of personal identifiers."""

from __future__ import annotations

import datetime as dt
import getpass
import os
import re
import socket
from pathlib import Path

from . import APP_NAME, __version__
from .checks import Diagnosis
from .livetest import QUESTIONS
from .store import Paths, Profile, load_events
from .verdict import Verdict

_MAC = re.compile(r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.I)
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9a-f]{0,4}:){3,7}[0-9a-f]{0,4}(?![\w:])", re.I)
_UUID = re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.I)
_MACHINE_ID = re.compile(r"\b[0-9a-f]{32}\b", re.I)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_HOME = re.compile(r"/(?:var/)?home/[^/\s:\"']+")


def _names() -> list[str]:
    names = {os.environ.get("USER", ""), socket.gethostname(), socket.gethostname().split(".")[0]}
    try:
        names.add(getpass.getuser())
    except (OSError, KeyError):
        pass
    # "deck" and "steamdeck" are the same on every SteamOS PC and identify no one.
    return sorted((n for n in names if len(n) > 1 and n not in ("deck", "steamdeck", "root")),
                  key=len, reverse=True)


def scrub(text: str, names: list[str] | None = None) -> str:
    text = _HOME.sub("~", text)
    for pattern in (_UUID, _MACHINE_ID, _MAC, _EMAIL, _IPV6):
        text = pattern.sub("[removed]", text)

    def ip(match: re.Match[str]) -> str:
        # CEC addresses such as 1.0.0.0 look like IP addresses but are only cable positions.
        parts = match[0].split(".")
        return match[0] if all(len(p) == 1 for p in parts) else "[removed]"

    text = _IPV4.sub(ip, text)
    for name in _names() if names is None else names:
        text = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", "[removed]", text)
    return text


def build(
    paths: Paths, diag: Diagnosis | None, profile: Profile | None, verdict: Verdict,
    install: list[str], names: list[str] | None = None,
) -> str:
    out = [
        f"{APP_NAME} report",
        f"App version: {__version__}",
        f"Created: {dt.datetime.now().astimezone():%Y-%m-%d %H:%M %z}",
        "",
        f"Result: {verdict.result}",
        verdict.reason,
        "",
        "CHECKS",
    ]
    for check in diag.checks if diag else []:
        out.append(f"[{check.status}] {check.title}: {check.detail}")
        if check.fix and check.status != "Pass":
            out.append(f"    Fix: {check.fix}")
    out += ["", "TV TEST (what the person saw)"]
    words = {True: "Yes", False: "No", None: "Not sure"}
    answers = profile.answers if profile else {}
    for key, question in QUESTIONS.items():
        out.append(f"{question} {words[answers[key]] if key in answers else 'Not tested'}")
    if profile and profile.sleep_handler:
        out.append(f"Sleep handled by: {profile.sleep_handler}. Wake: {profile.wake_outcome}.")
    out += ["", "INSTALLATION", *(install or ["No problems found."])]
    out += ["", "RECENT EVENTS"]
    for event in load_events(paths)[-20:]:
        when = dt.datetime.fromtimestamp(int(event.get("time", 0))).astimezone()
        out.append(f"{when:%Y-%m-%d %H:%M:%S} {event.get('event')}: {event.get('text')}")
    for title, path in (("SERVICE LOG", paths.log), ("TV TEST LOG", paths.app_log)):
        out += ["", f"{title} (last 80 lines)"]
        try:
            out += path.read_text("utf-8", "replace").splitlines()[-80:]
        except OSError:
            out.append("No log yet.")
    return scrub("\n".join(out) + "\n", names)


def default_name(folder: Path) -> Path:
    return folder / f"steamos-tv-control-report-{dt.datetime.now():%Y%m%d-%H%M}.txt"
