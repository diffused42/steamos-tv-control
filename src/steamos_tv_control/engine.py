"""What to do on sleep, resume and shutdown. No D-Bus or threads here, so it is easy to test."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from .cec import Backend, CecError, Denied, NoReply, Power, format_phys, valid_phys
from .native import Native

log = logging.getLogger("steamos-tv-control")


@dataclass(frozen=True)
class Policy:
    off_on_sleep: bool = True
    off_on_shutdown: bool = True
    on_at_wake: bool = True
    adapter_wait: float = 20.0  # seconds to wait for the adapter after resume
    native_grace: float = 4.0  # seconds SteamOS gets to wake the TV first
    attempts: int = 3
    attempt_wait: float = 5.0  # seconds to wait for the TV after each attempt
    settle: float = 2.0  # a TV that has just come on may ignore an input switch at first
    notice: float = 1.0  # time for the TV to announce an input switch
    refresh_pause: float = 1.0
    refresh_wait: float = 8.0
    poll: float = 0.5


@dataclass(frozen=True)
class Outcome:
    code: str
    text: str
    ok: bool


OFF_NATIVE = Outcome("native", "SteamOS turns the TV off itself.", True)
OFF_SENT = Outcome("sent", "Told the TV to turn off.", True)
OFF_NOT_SHOWING = Outcome("not_showing", "Left the TV alone: it is not showing this PC.", True)
OFF_UNKNOWN = Outcome("unknown_input", "Left the TV alone: its input is not known.", True)
OFF_DISABLED = Outcome("disabled", "Turned off in settings.", True)
OFF_REBOOT = Outcome("reboot", "Restarting, so the TV is left alone.", True)
OFF_UNKNOWN_KIND = Outcome("unknown_kind", "Shutdown type unknown, so the TV is left alone.", True)
ON_CONFIRMED = Outcome("confirmed", "The TV reports that it is on.", True)
ON_UNCONFIRMED = Outcome("unconfirmed", "Told the TV to turn on, but it did not answer.", False)
ON_STILL_OFF = Outcome("still_off", "The TV still reports that it is off.", False)
ON_NO_ADAPTER = Outcome("no_adapter", "The CEC adapter did not come back after resume.", False)
ON_SILENT = Outcome(
    "adapter_silent",
    "Nothing answered over CEC after sleep, even after resetting the adapter.",
    False,
)
ON_CANCELLED = Outcome("cancelled", "Stopped because the PC is going to sleep again.", True)
DENIED = Outcome("denied", "Not allowed to use CEC.", False)


def failed(exc: Exception) -> Outcome:
    return Outcome("failed", f"The command failed: {exc}", False)


class Engine:
    def __init__(
        self,
        backend: Backend,
        native: Native,
        policy: Policy,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> None:
        self.backend = backend
        self.native = native
        self.policy = policy
        self._clock = clock
        self._sleep = sleep
        self._cancelled = cancelled

    # --- off ---------------------------------------------------------------------------

    def _turn_off_if_showing(self) -> Outcome:
        try:
            active = self.backend.is_active()
            if active is None:
                return OFF_UNKNOWN
            if not active:
                return OFF_NOT_SHOWING
            self.backend.tv_standby()
        except Denied:
            return DENIED
        except CecError as exc:
            return failed(exc)
        return OFF_SENT

    def before_sleep(self) -> Outcome:
        if not self.policy.off_on_sleep:
            return OFF_DISABLED
        if self.native.read(quick=True).suspend_tv:
            return OFF_NATIVE  # cecd sends it; a second sender would compete
        return self._turn_off_if_showing()

    def before_shutdown(self, kind: str | None) -> Outcome:
        if not self.policy.off_on_shutdown:
            return OFF_DISABLED
        if kind in ("reboot", "kexec", "soft-reboot"):
            return OFF_REBOOT
        if kind not in ("power-off", "halt"):
            return OFF_UNKNOWN_KIND
        return self._turn_off_if_showing()

    # --- on ----------------------------------------------------------------------------

    def _adapter_ready(self) -> bool:
        try:
            return valid_phys(self.backend.physical_address()) and bool(
                self.backend.logical_addresses()
            )
        except Denied:
            raise
        except CecError:
            return False

    def _wait_until(self, test: Callable[[], bool], seconds: float) -> bool:
        end = self._clock() + seconds
        while not self._cancelled():
            if test():
                return True
            if self._clock() >= end:
                return False
            self._sleep(self.policy.poll)
        return False

    def _tv_on(self) -> bool:
        return self._power() == Power.ON

    def _power(self) -> Power | None:
        try:
            return self.backend.tv_power()
        except Denied:
            raise
        except CecError:
            return None

    def after_resume(self) -> Outcome:
        if not self.policy.on_at_wake:
            return OFF_DISABLED
        try:
            return self._after_resume()
        except Denied:
            return DENIED

    def _after_resume(self) -> Outcome:
        if not self._wait_until(self._adapter_ready, self.policy.adapter_wait):
            return ON_CANCELLED if self._cancelled() else ON_NO_ADAPTER
        was_on = self._tv_on()
        native_wakes = self.native.read(quick=True).wake_tv
        log.info("After resume: %s. SteamOS wakes the TV: %s", self._describe(), native_wakes)
        if was_on and not native_wakes:
            self._try(self.backend.tv_wake)  # in case the TV only claims to be on
        elif native_wakes and self._reachable():
            self._wait_until(self._tv_on, self.policy.native_grace)
        attempt = 0
        while not self._cancelled():
            if self._tv_on():
                if not was_on:
                    self._sleep(self.policy.settle)
                    if self._cancelled():
                        break
                return self._select_input()
            if attempt >= self.policy.attempts:
                break
            attempt += 1
            log.info("Turning the TV on, attempt %d of %d", attempt, self.policy.attempts)
            if not self._reachable():
                self._refresh(attempt)
            self._try(self.backend.tv_wake)
            if attempt > 1:
                self._try(self.backend.text_view_on)  # some TVs react only to this one
            self._wait_until(self._tv_on, self.policy.attempt_wait)
            log.info("After attempt %d: %s", attempt, self._describe())
        if self._cancelled():
            return ON_CANCELLED
        if self._power() is not None:
            return ON_STILL_OFF
        if not self._reachable():
            return ON_SILENT
        self._select_input()
        return ON_UNCONFIRMED

    def _try(self, command: Callable[[], None]) -> None:
        try:
            command()
        except Denied:
            raise
        except CecError as exc:
            log.info("Command failed: %s", exc)

    def _reachable(self) -> bool:
        try:
            return self.backend.tv_present()
        except Denied:
            raise
        except CecError:
            return False

    def _refresh(self, attempt: int = 1) -> None:
        log.info("Resetting the CEC adapter, try %d", attempt)
        self._try(lambda: self.backend.refresh(attempt))
        self._sleep(self.policy.refresh_pause)
        self._wait_until(self._adapter_ready, self.policy.refresh_wait)
        log.info("After the reset: %s", self._describe())

    def _describe(self) -> str:
        """The adapter's and TV's state in one line, for the report."""
        try:
            phys, logical = self.backend.physical_address(), self.backend.logical_addresses()
        except CecError as exc:
            return f"adapter not available ({exc})"
        power = self._power()
        return (
            f"address {format_phys(phys)}, device {logical}, "
            f"TV {'answers' if self._reachable() else 'does not answer'}, "
            f"TV power {power.name if power is not None else 'not reported'}"
        )

    def show_pc(self) -> None:
        """Switch the TV to this PC, and make sure SteamOS knows that it did."""
        self.backend.set_active_source()
        self._sleep(self.policy.notice)
        if self.backend.is_active() is False:
            # cecd notices only what the TV announces. Left like this, it would believe that
            # something else is showing and leave the TV on at the next sleep.
            log.info("SteamOS still believes that another input is showing")
            self._refresh()

    def _select_input(self) -> Outcome:
        """Select this PC's input once. Sending it repeatedly could fight the viewer."""
        for _ in range(2):
            try:
                self.show_pc()
                return ON_CONFIRMED
            except NoReply as exc:
                log.info("Input switch was not acknowledged: %s", exc)
                self._sleep(self.policy.poll)
            except Denied:
                raise
            except CecError as exc:
                return failed(exc)
        return Outcome("no_input", "The TV is on but did not accept the input switch.", False)
