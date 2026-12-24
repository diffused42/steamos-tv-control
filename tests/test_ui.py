"""The window, driven by keyboard only, against simulated hardware."""

from __future__ import annotations

import time

import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton

from steamos_tv_control import __version__
from steamos_tv_control.livetest import QUESTIONS
from steamos_tv_control.sim import SCENARIOS
from steamos_tv_control.store import Settings, load_profile, write_atomic
from steamos_tv_control.ui.context import sim_context
from steamos_tv_control.ui.window import Window


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def make(qt, tmp_path, monkeypatch):
    monkeypatch.delenv("APPIMAGE", raising=False)
    for name in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *_a, **_k: None)
    windows = []

    def build(name="good") -> Window:
        win = Window(sim_context(name, tmp_path / "sim"))
        win.show()
        win.activateWindow()
        windows.append(win)
        return win

    yield build
    for win in windows:
        settle(win)
        win.close()


def settle(win: Window, seconds: float = 20) -> None:
    end = time.monotonic() + seconds
    while True:
        QApplication.processEvents()
        if not win.busy:
            break
        assert time.monotonic() < end, "a job never finished"
        time.sleep(0.01)
    QApplication.processEvents()


def press(win: Window, target: QPushButton) -> None:
    assert target.isEnabled() and target.isVisible(), target.text()
    target.setFocus()
    QTest.keyClick(target, Qt.Key.Key_Return)
    settle(win)


def visible(win: Window) -> str:
    page = win.stack.currentWidget()
    return "\n".join(w.text() for w in page.findChildren(QLabel) if w.isVisible())


def button(win: Window, text: str) -> QPushButton:
    page = win.stack.currentWidget()
    return next(b for b in page.findChildren(QPushButton) if b.text() == text and b.isVisible())


def run_test(win: Window, replies: dict[str, str]) -> None:
    win.go(1)
    for step in ("power", "input", "sleep"):
        press(win, win.pages[1].starts[step])
        for key in (k for k in QUESTIONS if QUESTIONS[k] in visible(win)):
            if win.ctx.profile and key in win.ctx.profile.answers:
                continue
            press(win, button(win, replies.get(key, "Yes")))
            settle(win)
        while win.ctx.profile and any(
            k not in win.ctx.profile.answers
            for k in {"power": ["off", "on"], "input": ["input"],
                      "sleep": ["sleep_off", "controller", "wake_on", "wake_input"]}[step]
        ):
            key = next(k for k in QUESTIONS if k not in win.ctx.profile.answers)
            press(win, button(win, replies.get(key, "Yes")))


def test_whole_journey(make):
    win = make("native-off")
    press(win, win.pages[0].start)
    assert "1 failed" in visible(win) and "Fix: Use Install" in visible(win)
    run_test(win, {})
    win.go(2)
    assert "Compatible" in visible(win) and "Samsung" in visible(win)
    win.go(3)
    settle(win)
    assert "asks for your password" in visible(win)
    press(win, win.pages[3].go)
    settle(win)
    assert "Everything is in place" in visible(win)
    assert win.ctx.installer.installed and win.ctx.installer.problems() == []
    win.pages[3].remove_now(False)
    settle(win)
    assert not win.ctx.installer.installed


def test_answers_decide_the_verdict(make):
    win = make()
    press(win, win.pages[0].start)
    run_test(win, {"controller": "No", "wake_on": "Not sure"})
    win.go(2)
    text = visible(win)
    assert "Partly compatible" in text and "waking the PC with the controller" in text
    saved = load_profile(win.ctx.paths, win.ctx.diagnosis.tv_key)
    assert saved and saved.verdict == "Partly compatible" and saved.answers["wake_on"] is None


@pytest.mark.parametrize("name", ["no-adapter", "bad-address", "denied"])
def test_failed_checks_block_the_test_and_say_not_compatible(make, name):
    win = make(name)
    press(win, win.pages[0].start)
    win.go(1)
    assert "Fix the failed checks first" in visible(win)
    assert not any(b.isEnabled() for b in win.pages[1].starts.values())
    win.go(2)
    assert "Not compatible" in visible(win)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_every_page_opens_in_every_scenario(make, name):
    win = make(name)
    assert "SIMULATION" in "".join(w.text() for w in win.findChildren(QLabel))
    for _ in range(2):
        for index in range(5):
            win.go(index)
            settle(win)
            assert win.stack.currentWidget().horizontalScrollBar().maximum() == 0
        win.pages[0].run()
        settle(win)


def test_new_tv_gets_its_own_profile(make):
    from steamos_tv_control.sim import make_edid

    win = make()
    press(win, win.pages[0].start)
    run_test(win, {})
    edid = win.ctx.host.root / "sys/class/drm/card1-DP-1/edid"
    edid.write_bytes(make_edid("GSM", 0x1234, "LG TV"))
    win.go(0)
    press(win, win.pages[0].start)
    win.go(2)
    text = visible(win)
    assert "Not decided yet" in text and "LG TV" in text and "Samsung" in text


def test_report_is_written(make, tmp_path):
    win = make()
    press(win, win.pages[0].start)
    win.go(2)
    out = tmp_path / "r.txt"
    win.pages[2].write_report(out)
    text = out.read_text()
    assert "CHECKS" in text and "Radeon" in text and "Not tested" in text


def test_first_good_start_confirms_an_update(make, monkeypatch):
    win = make()
    press(win, win.pages[0].start)
    win.go(3)
    settle(win)
    press(win, win.pages[3].go)
    settle(win)
    store, paths = win.ctx.installer.store, win.ctx.paths
    write_atomic(store.app("0.0.1"), "old")
    write_atomic(paths.data / "last_good", "0.0.1\n")
    write_atomic(paths.unit, "unit from the old version\n")
    monkeypatch.setenv("APPIMAGE", str(store.app(__version__)))
    win.after_start()
    settle(win)
    assert store.last_good == __version__
    assert "--agent" in paths.unit.read_text()
    assert win.ctx.install_problems == []


def test_revert_page(make, monkeypatch):
    win = make()
    press(win, win.pages[0].start)
    win.go(3)
    settle(win)
    press(win, win.pages[3].go)
    settle(win)
    store = win.ctx.installer.store
    write_atomic(store.app("0.0.1"), "old")
    write_atomic(store.app("0.0.2"), "bad")
    store.mark_failed("0.0.2")
    Settings(off_on_shutdown=False).save(store.root / "0.0.1/saved/settings.json")
    win.go(4)
    settle(win)
    assert "Did not start" in visible(win)
    assert sum(b.text().startswith("Revert") for b in
               win.stack.currentWidget().findChildren(QPushButton)) == 1
    win.pages[4].revert_now("0.0.1")
    settle(win)
    assert store.current == "0.0.1" and not win.ctx.settings().off_on_shutdown


def test_toggle_reaches_steamos(make):
    win = make()
    press(win, win.pages[0].start)
    win.go(3)
    settle(win)
    press(win, win.pages[3].go)
    settle(win)
    box = win.pages[3].toggles["off_on_sleep"]
    box.setFocus()
    QTest.keyClick(box, Qt.Key.Key_Space)
    settle(win)
    assert win.ctx.native.read().suspend_tv is False
    assert "Everything is in place" in visible(win)


def test_keyboard_reaches_every_page(make):
    win = make()
    press(win, win.pages[0].start)
    seen = set()
    for _ in range(12):
        QTest.keyClick(QApplication.focusWidget() or win, Qt.Key.Key_Tab)
        seen.add(getattr(QApplication.focusWidget(), "text", lambda: "")())
    assert {"Check", "Run the checks again", "Continue to the TV test"} <= seen
    win.nav[0].setFocus()
    for index in range(1, 5):  # the page list works like a menu: arrows move through it
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Down)
        settle(win)
        assert win.stack.currentIndex() == index
