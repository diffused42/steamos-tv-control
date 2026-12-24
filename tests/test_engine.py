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
    assert "wake" not in tv.log and tv.log.count("active_source") == 1 and tv.showing_pc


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
    assert result.code == "adapter_silent" and not result.ok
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
    assert tv.showing_pc and tv.log[:2] == ["wake", "active_source"]


# --- found on real hardware with 0.1.0rc1 ---


def test_app_switching_the_input_does_not_leave_the_tv_on_at_sleep():
    """The owner's report: after the input test, sleep no longer turned the TV off."""
    tv = SimTv(showing_pc=False)
    eng = engine(tv, native(suspend_tv=False))
    eng.show_pc()
    assert tv.showing_pc
    assert eng.before_sleep().code == "sent" and tv.power is Power.STANDBY


def test_adapter_that_stops_passing_cec_in_sleep():
    """The owner's report: the TV went off at sleep but did not come back on."""
    tv = SimTv(power=Power.STANDBY, loses_cec_in_sleep=True)
    tv.resume()
    assert engine(tv).after_resume().code == "confirmed"
    assert tv.power is Power.ON and tv.showing_pc
    assert tv.log.count("refresh") == 1


def test_adapter_that_cannot_be_refreshed_is_reported_and_limited():
    tv = SimTv(power=Power.STANDBY, loses_cec_in_sleep=True, refresh_works=False)
    tv.resume()
    result = engine(tv).after_resume()
    assert result.code == "adapter_silent" and not result.ok
    assert tv.log.count("refresh") <= 3 and tv.now < 90


def test_tv_waking_on_another_input_still_turns_off_next_time():
    tv = SimTv(power=Power.STANDBY)
    tv.resume()
    tv.pick_input_by_remote(False)  # the TV comes up on, and announces, something else
    eng = engine(tv, native(suspend_tv=False))
    assert eng.after_resume().ok and tv.showing_pc
    assert eng.before_sleep().code == "sent"


def test_healthy_adapter_is_not_refreshed():
    tv = SimTv(power=Power.STANDBY)
    tv.resume()
    engine(tv).after_resume()
    assert "refresh" not in tv.log
