"""The main window: navigation, background jobs and start-up duties."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, __version__
from ..host import clean_env
from .context import Context
from .pages import CheckPage, InstallPage, ResultPage, TestPage, UpdatePage
from .style import QSS
from .widgets import Job, Page, label

NAMES = ["Check", "Test the TV", "Result", "Set up", "Updates"]


class Window(QMainWindow):
    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self.busy = False
        self.want_focus = False
        self._job: Job | None = None
        self.setWindowTitle(APP_NAME)
        self.setStyleSheet(QSS)
        self.resize(1180, 760)
        self.setMinimumSize(760, 480)

        nav = QWidget()
        nav.setObjectName("nav")
        nav.setFixedWidth(226)
        side = QVBoxLayout(nav)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(2)
        side.addWidget(label(APP_NAME, "navTitle"))
        self.group = QButtonGroup(self)
        self.nav: list[QPushButton] = []
        for index, name in enumerate(NAMES):
            item = QPushButton(name)
            item.setCheckable(True)
            item.setAutoDefault(True)
            self.group.addButton(item, index)
            self.nav.append(item)
            side.addWidget(item)
            QShortcut(QKeySequence(f"Ctrl+{index + 1}"), self, lambda i=index: self.go(i))
        side.addStretch(1)
        side.addWidget(label(f"Version {__version__}", "navFoot"))
        self.group.idClicked.connect(lambda index: self.go(index))

        self.stack = QStackedWidget()
        self.pages: list[Page] = [
            CheckPage(self), TestPage(self), ResultPage(self), InstallPage(self), UpdatePage(self),
        ]
        for page in self.pages:
            self.stack.addWidget(page)

        main = QWidget()
        columns = QHBoxLayout(main)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(0)
        columns.addWidget(nav)
        columns.addWidget(self.stack, 1)
        outer = QWidget()
        rows = QVBoxLayout(outer)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        if ctx.simulated:
            rows.addWidget(label(f"SIMULATION, not your TV. {ctx.simulated}.", "sim"))
        rows.addWidget(main, 1)
        self.setCentralWidget(outer)
        self.go(0)
        self.pages[0].start.setFocus()  # type: ignore[attr-defined]

    def go(self, index: int, focus: bool = False) -> None:
        """Show a page. ``focus`` moves on to its main button, for use without a mouse."""
        self.want_focus = focus
        self.stack.setCurrentIndex(index)
        self.nav[index].setChecked(True)
        page = self.pages[index]
        page.opened()
        if focus and isinstance(page, TestPage):
            page.starts["power"].setFocus()
        elif focus and isinstance(page, ResultPage):
            page.install.setFocus()

    def changed(self, refresh: bool = True) -> None:
        """Something learned on one page may matter to the others."""
        mark = " (needs repair)" if self.ctx.install_problems else ""
        self.nav[3].setText(NAMES[3] + mark)
        if refresh:
            self.pages[2].opened()

    def job(
        self,
        work: Callable[[Job], Any],
        done: Callable[[Any], None],
        state: QLabel,
        disable: list[Any],
        after: Callable[[], None] = lambda: None,
    ) -> Job | None:
        """Run ``work`` in the background. One at a time, so actions never overlap."""
        if self.busy:
            return None
        self.busy = True
        for widget in disable:
            widget.setEnabled(False)
        state.setText("Working")
        state.show()
        job = Job(self, work)
        self._job = job

        def finish() -> None:
            self.busy = False
            for widget in disable:
                widget.setEnabled(True)
            after()

        def good(result: Any) -> None:
            finish()
            state.setText("")
            done(result)

        def bad(text: str) -> None:
            finish()
            state.setText(text)

        job.told.connect(state.setText)
        job.finished_ok.connect(good)
        job.failed.connect(bad)
        job.start()
        return job

    # --- start-up and restart --------------------------------------------------------------

    def after_start(self, fell_back_from: str = "") -> None:
        """Runs once the window is up, which is the proof that this version works."""
        installer = self.ctx.installer
        if not installer.installed:
            return
        if fell_back_from:
            self.pages[4].state.setText(  # type: ignore[attr-defined]
                f"Version {fell_back_from} did not start, so the app went back to {__version__}."
            )
            self.go(4)

        def work(_: Job) -> list[str]:
            app = self.ctx.app_file()
            stored = installer.store.app(__version__)
            mine = app is not None and stored.exists() and app.exists() and app.samefile(stored)
            if mine and installer.store.confirm(__version__):
                installer.refresh_files()
            return installer.problems()

        def done(problems: list[str]) -> None:
            self.ctx.install_problems = problems
            self.changed(refresh=False)
            if problems and not fell_back_from:
                self.go(0)
                self.pages[0].state.setText(  # type: ignore[attr-defined]
                    "Setup needs repair: " + " ".join(problems) + " Run the checks, then open "
                    "Set up and press Repair."
                )

        self.job(work, done, QLabel(self), [])

    def restart(self) -> None:
        if self.ctx.simulated:
            return
        subprocess.Popen(
            [str(self.ctx.paths.launcher)], env=clean_env(), start_new_session=True
        )
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._job is not None and self._job.isRunning():
            self.ctx.test.sleep_timeout = 0
            self.pages[4].cancel()  # type: ignore[attr-defined]
            self._job.wait(5000)
        event.accept()


def start(ctx: Context, window: Window, fell_back_from: str = "") -> None:
    window.show()
    QTimer.singleShot(800, lambda: window.after_start(fell_back_from))
