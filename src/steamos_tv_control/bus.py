"""Small blocking D-Bus helper on top of jeepney."""

from __future__ import annotations

import os
from collections import deque
from types import TracebackType
from typing import Any

from jeepney import DBusAddress, MessageType, new_method_call
from jeepney.bus_messages import MatchRule, message_bus
from jeepney.io.blocking import DBusConnection, open_dbus_connection


class BusError(Exception):
    """A D-Bus call failed. ``name`` is the D-Bus error name, or "" for local failures."""

    def __init__(self, name: str, text: str = "") -> None:
        super().__init__(f"{name}: {text}" if text else name)
        self.name = name
        self.text = text


class Bus:
    def __init__(self, kind: str, timeout: float = 2.0) -> None:
        self.timeout = timeout
        try:
            self._conn: DBusConnection = open_dbus_connection(bus=kind, enable_fds=kind == "SYSTEM")
        except Exception as exc:  # jeepney raises several unrelated types here
            raise BusError("connect", str(exc)) from exc

    def __enter__(self) -> Bus:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def call(
        self,
        name: str,
        path: str,
        interface: str,
        method: str,
        signature: str | None = None,
        body: tuple[Any, ...] = (),
        timeout: float | None = None,
    ) -> tuple[Any, ...]:
        msg = new_method_call(DBusAddress(path, name, interface), method, signature, body)
        try:
            reply = self._conn.send_and_get_reply(msg, timeout=timeout or self.timeout)
        except TimeoutError as exc:
            raise BusError("timeout", f"{interface}.{method} did not answer") from exc
        except (OSError, EOFError) as exc:
            raise BusError("connection", str(exc)) from exc
        if reply.header.message_type == MessageType.error:
            from jeepney import HeaderFields

            err = str(reply.header.fields.get(HeaderFields.error_name, "unknown"))
            raise BusError(err, str(reply.body[0]) if reply.body else "")
        return tuple(reply.body)

    def get(self, name: str, path: str, interface: str, prop: str) -> Any:
        body = self.call(
            name, path, "org.freedesktop.DBus.Properties", "Get", "ss", (interface, prop)
        )
        return body[0][1]

    def get_all(self, name: str, path: str, interface: str) -> dict[str, Any]:
        body = self.call(
            name, path, "org.freedesktop.DBus.Properties", "GetAll", "s", (interface,)
        )
        return {key: value[1] for key, value in body[0].items()}

    def set(self, name: str, path: str, interface: str, prop: str, sig: str, value: Any) -> None:
        self.call(
            name,
            path,
            "org.freedesktop.DBus.Properties",
            "Set",
            "ssv",
            (interface, prop, (sig, value)),
        )

    def subscribe(self, sender: str, path: str, interface: str) -> SignalStream:
        """Receive every signal of one interface. The bus itself checks who the sender is."""
        remote = MatchRule(type="signal", sender=sender, path=path, interface=interface)
        reply = self._conn.send_and_get_reply(message_bus.AddMatch(remote), timeout=self.timeout)
        if reply.header.message_type == MessageType.error:
            raise BusError("AddMatch", str(reply.body))
        local = MatchRule(type="signal", path=path, interface=interface)
        return SignalStream(self._conn, local)


class SignalStream:
    def __init__(self, conn: DBusConnection, rule: MatchRule) -> None:
        self._conn = conn
        self._queue: deque[Any] = deque()
        self._handle = conn.filter(rule, queue=self._queue)

    def next(self, timeout: float | None = None) -> tuple[str, tuple[Any, ...]] | None:
        """Return (signal name, arguments), or None on timeout."""
        from jeepney import HeaderFields

        try:
            msg = self._conn.recv_until_filtered(self._queue, timeout=timeout)
        except TimeoutError:
            return None
        return str(msg.header.fields[HeaderFields.member]), tuple(msg.body)


def take_inhibitor(bus: Bus, what: str, why: str, mode: str = "delay") -> int:
    """Take a logind inhibitor lock. Close the returned descriptor to release it."""
    body = bus.call(
        "org.freedesktop.login1",
        "/org/freedesktop/login1",
        "org.freedesktop.login1.Manager",
        "Inhibit",
        "ssss",
        (what, "SteamOS TV Control", why, mode),
    )
    fd = body[0]
    return fd if isinstance(fd, int) else int(fd.to_raw_fd())


def release_inhibitor(fd: int | None) -> None:
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass
