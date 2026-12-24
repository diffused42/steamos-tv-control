"""The background service: watches logind and runs the engine at the right moments."""

from __future__ import annotations

import fcntl
import logging
import logging.handlers
import os
import threading
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path

from .bus import Bus, BusError, release_inhibitor, take_inhibitor
from .cec import CecdBackend
from .engine import Engine, Outcome, failed
from .native import SteamOsNative
from .store import Paths, Settings, add_event

log = logging.getLogger("steamos-tv-control")

LOGIND = "org.freedesktop.login1"
LOGIND_PATH = "/org/freedesktop/login1"
LOGIND_IFACE = "org.freedesktop.login1.Manager"

EventSink = Callable[[str, Outcome], None]
EngineFactory = Callable[[Callable[[], bool]], Engine]


def _shutdown(kind: str | None, engine: Engine) -> Outcome:
    return engine.before_shutdown(kind)


class Lock:
    """Only one process may act on sleep events: the service, or the app during a test."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._fd: int | None = None

    def acquire(self, wait: bool) -> bool:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            os.close(fd)
            return False
        self._fd = fd
        return True

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


class Watcher:
    def __init__(self, make_engine: EngineFactory, sink: EventSink) -> None:
        self._make_engine = make_engine
        self._sink = sink
        self._stop = threading.Event()
        self.ready = threading.Event()
        self._resume_cancel = threading.Event()
        self._resume: threading.Thread | None = None

    def stop(self) -> None:
        self._stop.set()
        self._resume_cancel.set()

    def run(self, poll: float | None = None) -> None:
        """Watch until stopped. ``poll`` is how often to look for stop(); None waits forever."""
        with Bus("SYSTEM") as bus:
            signals = bus.subscribe(LOGIND, LOGIND_PATH, LOGIND_IFACE)
            inhibitor = self._inhibit(bus)
            self.ready.set()
            kind: str | None = None
            shutdown_done = False
            try:
                while not self._stop.is_set():
                    item = signals.next(poll)
                    if item is None:
                        continue
                    name, args = item
                    if name == "PrepareForSleep" and args[0]:
                        self._cancel_resume()
                        self._report("sleep", lambda e: e.before_sleep())
                        release_inhibitor(inhibitor)
                        inhibitor = None
                    elif name == "PrepareForSleep":
                        release_inhibitor(inhibitor)  # a lost one would delay every sleep
                        inhibitor = self._inhibit(bus)
                        self._start_resume()
                    elif name == "PrepareForShutdownWithMetadata" and args[0]:
                        kind = str(args[1].get("type", ("s", ""))[1])
                    elif name == "PrepareForShutdown" and args[0]:
                        # systemd sends this one second, so the type is already known.
                        if not shutdown_done:
                            shutdown_done = True
                            self._cancel_resume()
                            self._report("shutdown", partial(_shutdown, kind))
                        release_inhibitor(inhibitor)
                        inhibitor = None
                    elif name == "PrepareForShutdown":  # shutdown was called off
                        kind, shutdown_done = None, False
                        release_inhibitor(inhibitor)
                        inhibitor = self._inhibit(bus)
            finally:
                release_inhibitor(inhibitor)
                self._cancel_resume()

    @staticmethod
    def _inhibit(bus: Bus) -> int | None:
        try:
            return take_inhibitor(bus, "sleep:shutdown", "Turn the TV off first")
        except BusError as exc:
            log.warning("Could not delay sleep, so the TV may stay on: %s", exc)
            return None

    def _report(self, event: str, action: Callable[[Engine], Outcome]) -> None:
        never = threading.Event()
        try:
            outcome = action(self._make_engine(never.is_set))
        except Exception as exc:  # the PC must still go to sleep
            log.exception("Unexpected error during %s", event)
            outcome = failed(exc)
        if outcome.code == "sent":
            time.sleep(0.3)  # let the message finish on the wire
        self._emit(event, outcome)

    def _emit(self, event: str, outcome: Outcome) -> None:
        log.info("%s: %s", event, outcome.text)
        try:
            self._sink(event, outcome)
        except OSError as exc:
            log.warning("Could not save the event: %s", exc)

    def _cancel_resume(self) -> None:
        self._resume_cancel.set()
        if self._resume is not None:
            self._resume.join(timeout=2.0)
            self._resume = None

    def _start_resume(self) -> None:
        self._cancel_resume()
        cancel = threading.Event()
        self._resume_cancel = cancel

        def work() -> None:
            try:
                outcome = self._make_engine(cancel.is_set).after_resume()
            except Exception as exc:
                log.exception("Unexpected error after resume")
                outcome = failed(exc)
            self._emit("wake", outcome)

        self._resume = threading.Thread(target=work, name="resume", daemon=True)
        self._resume.start()


def file_sink(paths: Paths) -> EventSink:
    def sink(event: str, outcome: Outcome) -> None:
        add_event(
            paths,
            {
                "time": int(time.time()),
                "event": event,
                "code": outcome.code,
                "text": outcome.text,
                "ok": outcome.ok,
            },
        )

    return sink


def real_engine(paths: Paths) -> EngineFactory:
    def make(cancelled: Callable[[], bool]) -> Engine:
        policy = Settings.load(paths.settings).policy()
        return Engine(CecdBackend(), SteamOsNative(), policy, cancelled=cancelled)

    return make


def start_log(path: Path) -> None:
    """Keep a small local log. Nothing is sent anywhere."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=200_000, backupCount=1)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[handler, logging.StreamHandler()],
    )


def main(paths: Paths) -> int:
    start_log(paths.log)
    lock = Lock(paths.lock)
    lock.acquire(wait=True)
    log.info("Service started")
    try:
        Watcher(real_engine(paths), file_sink(paths)).run()
    except (BusError, OSError, EOFError) as exc:
        log.error("Lost contact with the system service: %s", exc)
        return 1  # systemd starts the service again
    finally:
        lock.release()
    return 0
