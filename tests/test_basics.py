"""Addresses, kernel structures, EDID, verdicts and the report."""

from __future__ import annotations

import subprocess

import pytest

from steamos_tv_control import cec, report, sim
from steamos_tv_control.checks import Check, Diagnosis, Status
from steamos_tv_control.edid import Mode, parse
from steamos_tv_control.livetest import QUESTIONS
from steamos_tv_control.native import NativeState
from steamos_tv_control.store import Profile, add_event
from steamos_tv_control.verdict import COMPATIBLE, NOT, PARTLY, UNDECIDED, decide


@pytest.mark.parametrize(
    ("value", "text", "ok"),
    [(0x1000, "1.0.0.0", True), (0x2100, "2.1.0.0", True), (0, "0.0.0.0", False),
     (0xFFFF, "f.f.f.f", False)],
)
def test_physical_address(value, text, ok):
    assert cec.format_phys(value) == text
    assert cec.valid_phys(value) is ok


def test_ioctl_numbers_match_the_kernel_header(tmp_path):
    source = tmp_path / "c.c"
    source.write_text(
        "#include <stdio.h>\n#include <sys/ioctl.h>\n#include <linux/cec.h>\nint main(void){"
        'printf("%lu %lu %lu %zu %zu", (unsigned long)CEC_ADAP_G_CAPS,'
        "(unsigned long)CEC_ADAP_G_PHYS_ADDR,(unsigned long)CEC_ADAP_G_LOG_ADDRS,"
        "sizeof(struct cec_caps),sizeof(struct cec_log_addrs));return 0;}"
    )
    subprocess.run(["cc", "-o", tmp_path / "c", source], check=True)
    out = subprocess.run([tmp_path / "c"], capture_output=True, text=True, check=True).stdout
    assert list(map(int, out.split())) == [
        cec.CEC_ADAP_G_CAPS, cec.CEC_ADAP_G_PHYS_ADDR, cec.CEC_ADAP_G_LOG_ADDRS,
        cec._CAPS.size, cec._LOG_ADDRS.size,
    ]


def test_edid_is_read():
    tv = parse(sim.make_edid(phys=0x3000))
    assert tv is not None
    assert (tv.maker, tv.label, tv.physical) == ("SAM", "Samsung", 0x3000)
    assert tv.best() == Mode(3840, 2160, 60)
    assert max(m.hz for m in tv.modes) == 60  # nothing invented


def test_edid_key_does_not_hold_the_serial_number():
    first, second = parse(sim.make_edid(serial=1)), parse(sim.make_edid(serial=999999))
    assert first and second and first.key == second.key


def test_edid_120hz_only_when_reported():
    tv = parse(sim.make_edid(vics=(118, 97)))
    assert tv and tv.best() == Mode(3840, 2160, 120)


def test_edid_rejects_damage():
    good = sim.make_edid()
    assert parse(b"") is None
    assert parse(good[:100]) is None
    assert parse(good[:60] + bytes([good[60] ^ 255]) + good[61:]) is None
    for cut in range(128, 256):  # a cut-off extension must not crash
        parse(good[:cut])
    for i in range(128, 256):
        bad = bytearray(good)
        bad[i] ^= 0xFF
        bad[255] = 0
        bad[255] = -sum(bad[128:255]) % 256
        parse(bytes(bad))


def diag(**status: Status) -> Diagnosis:
    ids = ("steamos", "cec_device", "cec_address", "native", "tv")
    checks = [Check(i, i, status.get(i, Status.PASS), "detail", "fix") for i in ids]
    return Diagnosis(checks, "k", "TV", NativeState(running=status.get("native") != Status.FAIL))


ALL_YES: dict[str, bool | None] = dict.fromkeys(QUESTIONS, True)


def test_verdicts():
    assert decide(None, {}).result == UNDECIDED
    assert decide(diag(), {}).result == UNDECIDED
    assert decide(diag(), ALL_YES).result == COMPATIBLE
    assert decide(diag(cec_device=Status.FAIL), ALL_YES).result == NOT
    assert decide(diag(tv=Status.FAIL), {}).result == NOT
    assert decide(diag(), {"off": False, "on": False}).result == NOT
    partly = decide(diag(), {**ALL_YES, "controller": False, "wake_on": None})
    assert partly.result == PARTLY
    assert "waking the PC with the controller" in partly.reason
    assert "Not confirmed: TV on when the PC wakes" in partly.reason


def test_unsure_is_never_counted_as_working():
    for key in QUESTIONS:
        assert decide(diag(), {**ALL_YES, key: None}).result == PARTLY


def test_report_has_no_personal_details(paths):
    secret = (
        "/home/maria/x /var/home/maria/y aa:bb:cc:dd:ee:ff 192.168.1.20 fe80::1ff:fe23:4567:890a "
        "0f8fad5b-d9cb-469f-a165-70867728950e me@example.com maria couchpc "
        "0123456789abcdef0123456789abcdef"
    )
    add_event(paths, {"time": 0, "event": "wake", "text": secret})
    paths.log.write_text(secret + "\nCEC address 1.0.0.0 at 2026-12-24 12:10:11\n")
    names = ["maria", "couchpc"]
    out = report.build(paths, diag(), Profile("k", "TV"), decide(diag(), {}), [], names)
    for word in ("maria", "couchpc", "aa:bb", "192.168", "fe80", "0f8fad5b", "example.com",
                 "0123456789abcdef"):
        assert word not in out
    assert "CEC address 1.0.0.0 at 2026-12-24 12:10:11" in out
