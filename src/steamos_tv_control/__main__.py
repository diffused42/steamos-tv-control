"""Command line entry point. With no options it opens the window."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from . import APP_ID, APP_NAME, __version__
from .sim import SCENARIOS
from .store import Paths


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=APP_ID, description=APP_NAME)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--agent", action="store_true", help="run the background service")
    parser.add_argument("--checks", action="store_true", help="print the checks and exit")
    parser.add_argument("--self-check", action="store_true", help="confirm this version starts")
    parser.add_argument("--simulate", choices=sorted(SCENARIOS), help="use a pretend TV and PC")
    parser.add_argument("--after-fallback", metavar="VERSION", help=argparse.SUPPRESS)
    return parser


def self_check() -> int:
    """Open the whole window without a screen, against a pretend PC, and run the checks."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    from .installer import unit_text
    from .ui.context import sim_context
    from .ui.window import Window

    app = QApplication([])
    with tempfile.TemporaryDirectory(prefix="stc-check-") as folder:
        ctx = sim_context("good", Path(folder))
        window = Window(ctx)
        window.show()
        app.processEvents()
        ok = len(ctx.run_checks(lambda _: None).checks) > 5 and bool(unit_text(ctx.paths))
        window.close()
    return 0 if ok else 1


def note_fallback(paths: Paths, bad: str) -> None:
    """The launcher came back to this version. Restore what belongs to it."""
    from .host import Host
    from .installer import Installer
    from .native import SteamOsNative
    from .versions import VersionError, VersionStore

    store = VersionStore(paths)
    try:
        store.mark_failed(bad)
    except VersionError:
        return
    if store.restore_snapshot(__version__):
        Installer(paths, Host(), SteamOsNative()).restart_service()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.self_check:
        return self_check()
    paths = Paths.for_user()
    if args.after_fallback:
        note_fallback(paths, args.after_fallback)
    if args.agent:
        from .agent import main as agent_main

        return agent_main(paths)
    from .ui.context import real_context, sim_context

    ctx = sim_context(args.simulate) if args.simulate else real_context()
    if args.checks:
        for check in ctx.run_checks(lambda _: None).checks:
            print(f"[{check.status}] {check.title}: {check.detail}")
            if check.fix and check.status != "Pass":
                print(f"    Fix: {check.fix}")
        return 0
    if os.geteuid() == 0:
        print("Start this app as your normal user, not with sudo.", file=sys.stderr)
        if not args.simulate:
            return 2
    if not args.simulate:
        from .agent import start_log

        start_log(paths.app_log)
    from PySide6.QtWidgets import QApplication

    from .ui.window import Window, start

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName(APP_ID)
    window = Window(ctx)
    start(ctx, window, args.after_fallback or "")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
