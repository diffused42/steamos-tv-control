"""Turn the checks and the person's answers into one clear result."""

from __future__ import annotations

from dataclasses import dataclass

from .checks import Diagnosis, Status
from .livetest import QUESTIONS

COMPATIBLE = "Compatible"
PARTLY = "Partly compatible"
NOT = "Not compatible"
UNDECIDED = "Not decided yet"

MANUAL_STEPS = [
    "TV: turn on HDMI-CEC in the settings. On Samsung this is Settings > General > External "
    "Device Manager > Anynet+ (HDMI-CEC).",
    "BIOS: allow USB devices to wake the PC. Look for USB Wake, Wake on USB or Resume by USB.",
    "BIOS: turn ErP or EuP off. When it is on, USB ports lose power during sleep.",
    "Puck: plug it into a USB port on the PC itself, not a hub.",
]

SHORT = {
    "off": "turning the TV off",
    "on": "turning the TV on",
    "input": "switching the input",
    "sleep_off": "TV off when the PC sleeps",
    "controller": "waking the PC with the controller",
    "wake_on": "TV on when the PC wakes",
    "wake_input": "showing the PC after waking",
}


@dataclass(frozen=True)
class Verdict:
    result: str
    reason: str


def decide(diag: Diagnosis | None, answers: dict[str, bool | None]) -> Verdict:
    if diag is None:
        return Verdict(UNDECIDED, "Run the checks first.")
    for check_id in ("steamos", "cec_device", "cec_address", "native", "tv"):
        check = diag.get(check_id)
        if check.status is Status.FAIL and not (check_id == "native" and diag.native.running):
            return Verdict(NOT, f"{check.title}: {check.detail} {check.fix}".strip())
    missing = [k for k in QUESTIONS if k not in answers]
    if answers.get("off") is False and answers.get("on") is False:
        return Verdict(
            NOT,
            "The TV answered on the cable but did not react to off or on. Check the TV's "
            "HDMI-CEC setting, then test again.",
        )
    if missing:
        return Verdict(UNDECIDED, "The checks look usable. Finish the TV test to get a result.")
    bad = [SHORT[k] for k in QUESTIONS if answers[k] is False]
    unsure = [SHORT[k] for k in QUESTIONS if answers[k] is None]
    if not bad and not unsure:
        return Verdict(COMPATIBLE, "You confirmed that every step worked on this TV.")
    parts = []
    if bad:
        parts.append("Did not work: " + ", ".join(bad) + ".")
    if unsure:
        parts.append("Not confirmed: " + ", ".join(unsure) + ".")
    return Verdict(PARTLY, " ".join(parts))
