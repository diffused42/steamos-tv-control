"""Shared building blocks."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..checks import Check, Status
from ..installer import Change


def label(text: str, name: str = "", wrap: bool = True) -> QLabel:
    out = QLabel(text)
    out.setTextFormat(Qt.TextFormat.PlainText)
    out.setWordWrap(wrap)
    if name:
        out.setObjectName(name)
    return out


def button(text: str, action: Callable[[], object], primary: bool = False) -> QPushButton:
    out = QPushButton(text)
    out.setAutoDefault(True)  # Enter presses the focused button
    if primary:
        out.setObjectName("primary")
    out.clicked.connect(lambda: action())
    out.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return out


def row(*widgets: QWidget) -> QHBoxLayout:
    out = QHBoxLayout()
    out.setSpacing(12)
    for widget in widgets:
        out.addWidget(widget)
    out.addStretch(1)
    return out


def clear(layout: QLayout) -> None:
    while (item := layout.takeAt(0)) is not None:
        widget, inner = item.widget(), item.layout()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        elif inner is not None:
            clear(inner)


def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 14, 18, 14)
    layout.setSpacing(5)
    return frame, layout


def check_row(check: Check) -> QFrame:
    frame = QFrame()
    frame.setObjectName("card")
    outer = QHBoxLayout(frame)
    outer.setContentsMargins(16, 13, 18, 13)
    outer.setSpacing(16)
    chip = label(str(check.status), "chip", wrap=False)
    chip.setProperty("kind", str(check.status))
    chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
    chip.setFixedWidth(86)
    outer.addWidget(chip, 0, Qt.AlignmentFlag.AlignTop)
    text = QVBoxLayout()
    text.setSpacing(3)
    text.addWidget(label(check.title, "cardTitle"))
    text.addWidget(label(check.detail, "muted"))
    if check.fix and check.status is not Status.PASS:
        text.addWidget(label("Fix: " + check.fix, "fix"))
    outer.addLayout(text, 1)
    return frame


def change_row(change: Change) -> QFrame:
    frame, layout = card()
    title = change.what + ("  (asks for your password)" if change.admin else "")
    layout.addWidget(label(title, "cardTitle"))
    layout.addWidget(label(change.detail, "muted"))
    return frame


class Page(QScrollArea):
    """A scrolling page with a title and one line saying what it is for."""

    def __init__(self, title: str, lead: str) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("page")
        self.body = QVBoxLayout(inner)
        self.body.setContentsMargins(34, 26, 34, 30)
        self.body.setSpacing(12)
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.body.addWidget(label(title, "title"))
        self.lead = label(lead, "lead")
        self.body.addWidget(self.lead)
        self.setWidget(inner)

    def section(self) -> QVBoxLayout:
        out = QVBoxLayout()
        out.setSpacing(10)
        self.body.addLayout(out)
        return out

    def focusNextPrevChild(self, forward: bool) -> bool:
        moved = super().focusNextPrevChild(forward)
        target = self.window().focusWidget()
        inner = self.widget()
        if target is not None and inner is not None and inner.isAncestorOf(target):
            self.ensureWidgetVisible(target, 0, 60)
        return moved

    def opened(self) -> None:
        """Called each time the page is shown."""


class Job(QThread):
    """Runs one function off the window's thread."""

    told = Signal(str)
    progressed = Signal(int, int)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, parent: QObject, work: Callable[[Job], Any]) -> None:
        super().__init__(parent)
        self._work = work

    def run(self) -> None:
        try:
            result = self._work(self)
        except Exception as exc:  # shown to the person, never lost
            self.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.finished_ok.emit(result)
