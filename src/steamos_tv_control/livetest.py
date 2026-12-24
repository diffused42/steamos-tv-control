"""The guided TV test. It performs actions; the person says what actually happened."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .agent import LOGIND, LOGIND_IFACE, LOGIND_PATH, EngineFactory, Lock, Watcher, file_sink
from .bus import Bus, BusError, release_inhibitor, take_inhibitor
from .cec import Backend, CecError
from .engine import Outcome, failed
from .store import Paths, load_events

QUESTIONS: dict[str, str] = {
    "off": "Did the TV turn off?",
    "on": "Did the TV turn back on by itself?",
    "input": "Did the TV switch back to the PC by itself?",
    "sleep_off": "Did the TV turn off when the PC went to sleep?",
    "controller": "Did the Steam Controller wake the PC?",
    "wake_on": "Did the TV turn on by itself after the PC woke?",
    "wake_input": "Did the TV show the PC without you changing the input?",
}

STEPS: dict[str, list[str]] = {
    "power": ["off", "on"],
    "input": ["input"],
    "sleep": ["sleep_off", "controller", "wake_on", "wake_input"],
}


@dataclass
class StepResult:
    ok: bool  # the commands were accepted; says nothing about what the TV did
    text: str
    sleep_handler: str = ""
    wake_outcome: str = ""


@dataclass
class LiveTest:
    backend: Backend
    paths: Paths
    make_engine: EngineFactory
    sleep: Callable[[float], None] = time.sleep
    use_logind: bool = True
    off_seconds: float = 12.0
    sleep_timeout: float = 900.0
    answers: dict[str, bool | None] = field(default_factory=dict)

    def run_power(self, tell: Callable[[str], None]) -> StepResult:
        """TV off, wait, TV on. Holds a sleep lock, as some setups sleep when the TV goes off."""
        fd, bus = None, None
        if self.use_logind:
            try:
                bus = Bus("SYSTEM")
                fd = take_inhibitor(bus, "sleep", "Testing the TV", mode="block")
            except BusError:
                pass
        try:
            tell("Turning the TV off")
            self.backend.tv_standby()
            self.sleep(self.off_seconds)
            tell("Turning the TV on")
            self.backend.tv_wake()
            self.sleep(4)
            self.make_engine(lambda: False).show_pc()
            self.sleep(4)
        except CecError as exc:
            return StepResult(False, f"A command failed: {exc}")
        finally:
            release_inhibitor(fd)
            if bus is not None:
                bus.close()
        return StepResult(True, "Both commands were sent.")

    def run_input(self, tell: Callable[[str], None], wait: float = 10.0) -> StepResult:
        tell("Change the TV to another input now")
        self.sleep(wait)
        tell("Switching the TV to the PC")
        try:
            self.make_engine(lambda: False).show_pc()
            self.sleep(4)
        except CecError as exc:
            return StepResult(False, f"The command failed: {exc}")
        return StepResult(True, "The command was sent.")

    def run_sleep(self, tell: Callable[[str], None]) -> StepResult:
        """A real sleep. The installed service handles it if running, otherwise this app does."""
        events: list[tuple[str, Outcome]] = []
        lock = Lock(self.paths.lock)
        own = lock.acquire(wait=False)
        began = int(time.time())
        watcher: Watcher | None = None
        thread: threading.Thread | None = None
        errors: list[BaseException] = []
        try:
            if own:
                save = file_sink(self.paths)

                def sink(event: str, outcome: Outcome) -> None:
                    events.append((event, outcome))
                    save(event, outcome)

                watcher = Watcher(self.make_engine, sink)
                active = watcher

                def work() -> None:
                    try:
                        active.run(poll=0.5)
                    except Exception as exc:
                        errors.append(exc)
                        active.ready.set()

                thread = threading.Thread(target=work, daemon=True)
                thread.start()
                watcher.ready.wait(5)
                if errors:
                    return StepResult(False, f"Could not watch for sleep: {errors[0]}")
            tell("Going to sleep. Wake the PC with the Steam Controller")
            try:
                with Bus("SYSTEM", 25.0) as bus:
                    bus.call(LOGIND, LOGIND_PATH, LOGIND_IFACE, "Suspend", "b", (False,))
            except BusError as exc:
                return StepResult(False, f"SteamOS did not allow sleep: {exc}")
            end = time.monotonic() + self.sleep_timeout  # this clock stops during sleep
            while time.monotonic() < end:
                if not own:
                    events = [
                        (str(e.get("event")), Outcome(str(e.get("code")), str(e.get("text")),
                                                      bool(e.get("ok"))))
                        for e in load_events(self.paths)
                        if int(e.get("time", 0)) >= began
                    ]
                if any(name == "wake" for name, _ in events):
                    break
                self.sleep(0.5)
        finally:
            if watcher:
                watcher.stop()
            if thread:
                thread.join(3)
            lock.release()
        none = failed(TimeoutError("no event was recorded"))
        slept = next((o for n, o in events if n == "sleep"), none)
        woke = next((o for n, o in reversed(events) if n == "wake"), none)
        return StepResult(
            slept.ok and woke.ok,
            f"Sleep: {slept.text} Wake: {woke.text}",
            sleep_handler=slept.code,
            wake_outcome=woke.code,
        )
