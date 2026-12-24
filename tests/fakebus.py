"""Stand-ins for logind, cecd and SteamOS Manager on a private message bus."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

from jeepney import (
    DBusAddress,
    HeaderFields,
    MessageType,
    new_error,
    new_method_return,
    new_signal,
)
from jeepney.bus_messages import message_bus
from jeepney.io.blocking import open_dbus_connection

from steamos_tv_control.cec import CecError, Denied, NoReply
from steamos_tv_control.sim import SimTv

CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>custom</type><listen>unix:path={sock}</listen>
<policy context="default"><allow user="*"/><allow own="*"/>
<allow send_type="method_call"/><allow send_type="signal"/>
<allow send_requested_reply="true"/><allow receive_type="method_call"/>
<allow receive_type="signal"/><allow receive_requested_reply="true"/>
<allow eavesdrop="false" send_destination="*"/></policy></busconfig>"""


class PrivateBus:
    def __init__(self, folder: Path) -> None:
        sock = folder / "bus"
        conf = folder / "bus.conf"
        conf.write_text(CONFIG.format(sock=sock))
        self.address = f"unix:path={sock}"
        self.proc = subprocess.Popen(["dbus-daemon", f"--config-file={conf}", "--nofork"])
        for _ in range(100):
            if sock.exists():
                return
            time.sleep(0.02)
        raise RuntimeError("dbus-daemon did not start")

    def close(self) -> None:
        self.proc.terminate()
        self.proc.wait(5)


class Service:
    name = ""

    def __init__(self) -> None:
        self.conn = open_dbus_connection(bus="SESSION", enable_fds=True)
        self.conn.send_and_get_reply(message_bus.RequestName(self.name))
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.lock = threading.RLock()
        self.running = True
        self.thread.start()

    def close(self) -> None:
        self.running = False
        self.thread.join(2)
        self.conn.close()

    def _loop(self) -> None:
        while self.running:
            try:
                msg = self.conn.receive(timeout=0.1)
            except TimeoutError:
                continue
            except Exception:
                return
            if msg.header.message_type != MessageType.method_call:
                continue
            fields = msg.header.fields
            try:
                sig, body = self.handle(
                    fields[HeaderFields.path], fields.get(HeaderFields.interface),
                    fields[HeaderFields.member], msg.body,
                )
                reply = new_method_return(msg, sig, body)
            except LookupError as exc:
                reply = new_error(msg, "org.freedesktop.DBus.Error.UnknownMethod", "s", (str(exc),))
            except Denied:
                reply = new_error(msg, "org.freedesktop.DBus.Error.AccessDenied", "s", ("no",))
            except NoReply:
                reply = new_error(msg, "com.steampowered.CecDaemon1.TxError.Nack", "s", ("nack",))
            except CecError as exc:
                reply = new_error(msg, "com.steampowered.CecDaemon1.Error", "s", (str(exc),))
            with self.lock:
                self.conn.send(reply)
            for item in reply.body:  # a real logind keeps no copy of the caller's end
                if hasattr(item, "close"):
                    item.close()

    def handle(self, path, interface, member, body):
        raise LookupError(member)


class FakeLogind(Service):
    name = "org.freedesktop.login1"
    PATH = "/org/freedesktop/login1"
    IFACE = "org.freedesktop.login1.Manager"

    def __init__(self, journal: list[str]) -> None:
        self.journal = journal
        self.locks: list[tuple[int, str, str]] = []
        self.inhibit_max = 5.0
        self.suspend_calls = 0
        super().__init__()

    def handle(self, path, interface, member, body):
        if member == "Inhibit":
            read, write = os.pipe()
            os.set_blocking(read, False)
            self.locks.append((read, body[0], body[3]))
            return "h", (os.fdopen(write, "wb"),)
        if member == "Suspend":
            self.suspend_calls += 1
            threading.Thread(target=self.cycle, daemon=True).start()
            return None, ()
        raise LookupError(member)

    def held(self, what: str = "sleep", mode: str = "delay") -> int:
        count = 0
        for fd, kinds, kind_mode in list(self.locks):
            try:
                gone = os.read(fd, 1) == b""
            except BlockingIOError:
                gone = False
            if gone:
                self.locks.remove((fd, kinds, kind_mode))
                os.close(fd)
            elif what in kinds.split(":") and kind_mode == mode:
                count += 1
        return count

    def wait_held(self, count: int = 1, seconds: float = 10) -> None:
        end = time.monotonic() + seconds
        while self.held() < count:
            if time.monotonic() > end:
                raise AssertionError("the inhibitor lock was never taken")
            time.sleep(0.05)

    def _signal(self, name: str, sig: str, body: tuple) -> None:
        emitter = DBusAddress(self.PATH, interface=self.IFACE)
        with self.lock:
            self.conn.send(new_signal(emitter, name, sig, body))

    def _wait_release(self, what: str) -> float:
        began = time.monotonic()
        while self.held(what) and time.monotonic() - began < self.inhibit_max:
            time.sleep(0.02)
        return time.monotonic() - began

    def sleep(self) -> float:
        self._signal("PrepareForSleep", "b", (True,))
        waited = self._wait_release("sleep")
        self.journal.append("suspended")
        return waited

    def wake(self) -> None:
        self.journal.append("resumed")
        self._signal("PrepareForSleep", "b", (False,))

    def cycle(self) -> None:
        self.sleep()
        time.sleep(0.3)
        self.wake()

    def shutdown(self, kind: str | None) -> float:
        if kind is not None:
            meta = {"type": ("s", kind)}
            self._signal("PrepareForShutdownWithMetadata", "ba{sv}", (True, meta))
        self._signal("PrepareForShutdown", "b", (True,))
        waited = self._wait_release("shutdown")
        self.journal.append("down")
        return waited


class FakeCecd(Service):
    """Speaks cecd's real interface names, backed by a simulated TV on real time."""

    name = "com.steampowered.CecDaemon1"
    DEVICE = "/com/steampowered/CecDaemon1/Devices/Cec0"

    def __init__(self, tv: SimTv, journal: list[str], wake_tv=True, suspend_tv=True) -> None:
        self.tv = tv
        self.journal = journal
        self.config = {"WakeTv": wake_tv, "SuspendTv": suspend_tv, "AllowStandby": False}
        self._last = time.monotonic()
        super().__init__()

    def handle(self, path, interface, member, body):
        now = time.monotonic()
        self.tv.sleep(now - self._last)
        self._last = now
        before = len(self.tv.log)
        try:
            return self._handle(path, interface, member, body)
        finally:
            self.journal.extend(self.tv.log[before:])

    def _props(self):
        tv = self.tv
        try:
            phys, logical = tv.physical_address(), tv.logical_addresses()
        except Denied:
            raise
        except CecError:
            return None
        return {
            "PhysicalAddress": ("q", phys),
            "LogicalAddresses": ("ay", bytes(logical)),
            "Active": ("b", bool(tv.is_active())),
        }

    def _handle(self, path, interface, member, body):
        tv = self.tv
        if member == "GetManagedObjects":
            props = self._props()
            objects = {} if props is None else {self.DEVICE: {f"{self.name}.CecDevice1": props}}
            return "a{oa{sa{sv}}}", (objects,)
        if member == "GetAll" and body[0].endswith("Config1"):
            return "a{sv}", ({k: ("b", v) for k, v in self.config.items()},)
        if member == "Reload" and interface.endswith("Config1"):
            tv.refresh()
            return None, ()
        if member == "Get":
            props = self._props() or {}
            return "v", (props[body[1]],)
        if member == "Poll":
            if not tv.tv_present():
                raise NoReply("nack")
            return None, ()
        if member == "Standby":
            tv.tv_standby()
            return None, ()
        if member == "Wake":
            tv.tv_wake()
            return None, ()
        if member == "SetActiveSource":
            tv.set_active_source()
            return None, ()
        if member == "SendRawMessage":
            tv.text_view_on()
            return "u", (1,)
        if member == "SendReceiveRawMessage":
            if bytes(body[0]) == b"\x8f":
                power = tv.tv_power()
                if power is None:
                    raise NoReply("timeout")
                return "ay", (bytes([0x90, power]),)
            return "ay", (b"\x47TV",)
        raise LookupError(member)


class FakeManager(Service):
    """SteamOS Manager. ``version`` 1 has only the older single CEC setting."""

    name = "com.steampowered.SteamOSManager1"

    def __init__(self, cecd: FakeCecd, version: int = 2) -> None:
        self.cecd = cecd
        self.version = version
        self.screen = {"WakeTv": cecd.config["WakeTv"], "SuspendTv": cecd.config["SuspendTv"]}
        super().__init__()

    def handle(self, path, interface, member, body):
        want = f"HdmiCec{self.version}"
        if not body[0].endswith(want):
            raise LookupError(body[0])
        if member == "GetAll":
            return "a{sv}", ({k: ("b", v) for k, v in self.screen.items()},)
        if member == "Get":
            return "v", (("u", 2 if self.cecd.config["WakeTv"] else 1),)
        if member == "Set" and self.version == 1:
            self.cecd.config["WakeTv"] = body[2][1] == 2
            return None, ()
        if member == "Set":
            # Like the bug in issue 2916: writing the value already shown does nothing.
            if self.screen[body[1]] != body[2][1]:
                self.screen[body[1]] = body[2][1]
                self.cecd.config[body[1]] = body[2][1]
            return None, ()
        raise LookupError(member)
