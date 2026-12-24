from __future__ import annotations

from dataclasses import replace

import pytest

from steamos_tv_control.cec import Power
from steamos_tv_control.engine import Engine, Policy
from steamos_tv_control.sim import SimNative, SimTv


def engine(tv: SimTv, native: SimNative | None = None, cancelled=lambda: False, **policy) -> Engine:
    return Engine(tv, native or SimNative(), Policy(**policy), tv.clock, tv.sleep, cancelled)


def native(**changes) -> SimNative:
    out = SimNative()
    out.state = replace(out.state, **changes)
    return out


# --- sleep and shutdown ---


def test_steamos_handles_sleep_so_the_app_sends_nothing():
    tv = SimTv()
    assert engine(tv).before_sleep().code == "native"
    assert tv.log == []


def test_app_covers_a_reset_steamos_setting():
    tv = SimTv()
    assert engine(tv, native(suspend_tv=False)).before_sleep().code == "sent"
    assert tv.log == ["standby"] and tv.power is Power.STANDBY


def test_other_input_is_left_alone():
    tv = SimTv(showing_pc=False)
    assert engine(tv, native(suspend_tv=False)).before_sleep().code == "not_showing"
    assert engine(tv).before_shutdown("power-off").code == "not_showing"
    assert tv.log == []


@pytest.mark.parametrize(
    ("kind", "code", "sent"),
    [("power-off", "sent", ["standby"]), ("halt", "sent", ["standby"]), ("reboot", "reboot", []),
     ("soft-reboot", "reboot", []), ("kexec", "reboot", []), (None, "unknown_kind", []),
     ("new-kind", "unknown_kind", [])],
)
def test_shutdown_kinds(kind, code, sent):
    tv = SimTv()
    assert engine(tv).before_shutdown(kind).code == code
    assert tv.log == sent


def test_switched_off_behaviour_stays_off():
    tv = SimTv(power=Power.STANDBY)
    eng = engine(tv, native(suspend_tv=False), off_on_sleep=False, off_on_shutdown=False,
                 on_at_wake=False)
    outcomes = (eng.before_sleep(), eng.before_shutdown("power-off"), eng.after_resume())
    codes = {o.code for o in outcomes}
    assert codes == {"disabled"} and tv.log == []


def test_unknown_input_is_left_alone():
    tv = SimTv()
    tv.is_active = lambda: None  # type: ignore[method-assign]
    assert engine(tv).before_shutdown("power-off").code == "unknown_input"
    assert tv.log == []


# --- resume ---


def test_native_wake_worked_so_only_the_input_is_selected():
    tv = SimTv(showing_pc=False)
    assert engine(tv).after_resume().code == "confirmed"
    assert tv.log == ["active_source"] and tv.showing_pc


def test_missed_native_wake_is_retried():
    tv = SimTv(power=Power.STANDBY, showing_pc=False, wakes_ignored=1)
    assert engine(tv).after_resume().code == "confirmed"
    assert tv.log.count("wake") == 2 and tv.log.count("active_source") == 1
    assert tv.power is Power.ON and tv.showing_pc


def test_slow_adapter_and_late_address():
    tv = SimTv(power=Power.STANDBY, ready_after=6, address_after=11)
    assert engine(tv).after_resume().code == "confirmed"
    assert tv.now >= 11


def test_missing_adapter_gives_up_in_time():
    tv = SimTv(device=False)
    assert engine(tv).after_resume().code == "no_adapter"
    assert tv.log == [] and tv.now < 25


def test_invalid_address_after_resume_sends_nothing():
    tv = SimTv(phys=0xFFFF, logical=())
    assert engine(tv).after_resume().code == "no_adapter"
    assert tv.log == []


def test_silent_tv_is_tried_a_limited_number_of_times():
    tv = SimTv(answers=False, power=Power.STANDBY)
    result = engine(tv).after_resume()
    assert result.code in ("unconfirmed", "no_input") and not result.ok
    assert tv.log.count("wake") == 3 and tv.now < 60


def test_tv_that_ignores_wake_is_reported():
    tv = SimTv(reacts=False, power=Power.STANDBY)
    result = engine(tv).after_resume()
    assert result.code == "still_off" and not result.ok
    assert tv.log.count("wake") == 3


def test_quiet_tv_still_gets_its_commands():
    tv = SimTv(reports_power=False, power=Power.STANDBY)
    assert engine(tv).after_resume().code == "unconfirmed"
    assert "active_source" in tv.log and tv.power is Power.ON


def test_permission_denied():
    tv = SimTv(denied=True)
    assert engine(tv).after_resume().code == "denied"
    assert engine(tv, native(suspend_tv=False)).before_sleep().code == "denied"


def test_going_back_to_sleep_stops_retries():
    tv = SimTv(power=Power.STANDBY, wakes_ignored=99)
    assert engine(tv, cancelled=lambda: tv.now > 7).after_resume().code == "cancelled"
    assert tv.log.count("wake") <= 2


def test_viewer_changing_input_later_is_not_fought():
    tv = SimTv(power=Power.STANDBY)
    engine(tv).after_resume()
    sent = len(tv.log)
    tv.showing_pc = False
    tv.sleep(120)
    assert len(tv.log) == sent and not tv.showing_pc


def test_input_switch_waits_until_the_tv_is_ready():
    tv = SimTv(power=Power.STANDBY, showing_pc=False)
    sent = []
    original = tv.set_active_source
    tv.set_active_source = lambda: (sent.append(tv.now), original())  # type: ignore
    engine(tv, native(wake_tv=False)).after_resume()
    assert len(sent) == 1 and sent[0] >= tv.turn_on_seconds + 2


def test_tv_already_on_is_switched_at_once():
    tv = SimTv(showing_pc=False)
    engine(tv, native(wake_tv=False)).after_resume()
    assert tv.now == 0 and tv.showing_pc
