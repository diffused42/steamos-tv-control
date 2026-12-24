"""The five pages."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QMessageBox,
    QProgressBar,
    QPushButton,
)

from .. import __version__, report, updater
from ..checks import Diagnosis, Status
from ..installer import Plan
from ..livetest import QUESTIONS, STEPS, StepResult
from ..store import all_profiles, write_atomic
from ..verdict import MANUAL_STEPS
from .widgets import Job, Page, button, card, change_row, check_row, clear, label, row

if TYPE_CHECKING:
    from .window import Window

ANSWER_WORDS = {True: "Yes", False: "No", None: "Not sure"}


class CheckPage(Page):
    def __init__(self, win: Window) -> None:
        super().__init__(
            "Check this PC and TV",
            "Turn the TV on and show the PC first. These checks change nothing.",
        )
        self.win = win
        self.start = button("Run the checks", self.run, primary=True)
        self.next = button("Continue to the TV test", lambda: win.go(1, focus=True))
        self.next.hide()
        self.body.addLayout(row(self.start, self.next))
        self.state = label("", "muted")
        self.body.addWidget(self.state)
        self.results = self.section()

    def run(self) -> None:
        clear(self.results)
        self.next.hide()
        self.win.job(
            lambda job: self.win.ctx.run_checks(job.told.emit),
            self.show_result, self.state, [self.start],
        )

    def show_result(self, diag: Diagnosis) -> None:
        count = {s: sum(c.status is s for c in diag.checks) for s in Status}
        self.state.setText(
            f"{count[Status.PASS]} passed, {count[Status.FAIL]} failed, "
            f"{count[Status.UNKNOWN]} unknown."
        )
        order = [Status.FAIL, Status.UNKNOWN, Status.PASS]
        for check in sorted(diag.checks, key=lambda c: order.index(c.status)):
            self.results.addWidget(check_row(check))
        self.start.setText("Run the checks again")
        self.next.show()
        self.next.setFocus()
        self.win.changed()


class TestPage(Page):
    INTRO: ClassVar[dict[str, tuple[str, str]]] = {
        "power": (
            "1. Off and on",
            "The TV turns off for about 12 seconds, then the app turns it on again. "
            "If it stays off, use the TV remote.",
        ),
        "input": (
            "2. Switch input",
            "After you press Start, use the TV remote to pick another input. "
            "After 10 seconds the app switches the TV back to the PC.",
        ),
        "sleep": (
            "3. Sleep and wake",
            "The PC really goes to sleep. Save your work first. Wait 30 seconds, then press the "
            "Steam button on the controller. If that does nothing, press the PC's power button.",
        ),
    }

    def __init__(self, win: Window) -> None:
        super().__init__(
            "Test the TV",
            "A command can be accepted and still do nothing, so the app asks what you saw.",
        )
        self.win = win
        self.gate = label("Run the checks first.", "notice")
        self.body.addWidget(self.gate)
        self.boxes: dict[str, Any] = {}
        self.starts: dict[str, QPushButton] = {}
        for step in STEPS:
            title, text = self.INTRO[step]
            frame, layout = card()
            layout.addWidget(label(title, "cardTitle"))
            layout.addWidget(label(text, "muted"))
            start = button("Start", partial(self.run_step, step), primary=step == "power")
            layout.addLayout(row(start))
            state = label("", "fix")
            state.hide()
            layout.addWidget(state)
            asked = self.section_in(layout)
            self.starts[step] = start
            self.boxes[step] = (state, asked)
            self.body.addWidget(frame)
        self.done = button("See the result", lambda: win.go(2, focus=True), primary=True)
        self.body.addLayout(row(self.done))

    @staticmethod
    def section_in(layout: Any) -> Any:
        from PySide6.QtWidgets import QVBoxLayout

        out = QVBoxLayout()
        out.setSpacing(8)
        layout.addLayout(out)
        return out

    def opened(self) -> None:
        diag = self.win.ctx.diagnosis
        blocked = diag is None or any(
            diag.status(c) is Status.FAIL for c in ("cec_device", "cec_address", "conflicts")
        ) or not diag.native.running
        self.gate.setText(
            "Run the checks first." if diag is None else "Fix the failed checks first."
        )
        self.gate.setVisible(blocked)
        for start in self.starts.values():
            start.setEnabled(not blocked and not self.win.busy)
        for step in STEPS:
            self.show_answers(step)

    def run_step(self, step: str) -> None:
        state, asked = self.boxes[step]
        clear(asked)
        state.show()
        test = self.win.ctx.test
        action = {"power": test.run_power, "input": test.run_input, "sleep": test.run_sleep}[step]
        self.win.job(
            lambda job: action(job.told.emit),
            lambda result: self.ask(step, result), state, list(self.starts.values()),
        )

    def ask(self, step: str, result: StepResult) -> None:
        state, _ = self.boxes[step]
        state.setText(result.text)
        ctx = self.win.ctx
        if step == "sleep" and result.sleep_handler and ctx.profile:
            ctx.profile.sleep_handler = result.sleep_handler
            ctx.profile.wake_outcome = result.wake_outcome
            ctx.save()
        if ctx.profile:
            for key in STEPS[step]:
                ctx.profile.answers.pop(key, None)
        self.next_question(step)

    def next_question(self, step: str) -> None:
        _, asked = self.boxes[step]
        clear(asked)
        answers = self.win.ctx.profile.answers if self.win.ctx.profile else {}
        waiting = [k for k in STEPS[step] if k not in answers]
        self.show_answers(step)
        if not waiting:
            self.win.changed()
            following = {"power": "input", "input": "sleep"}.get(step)
            (self.starts[following] if following else self.done).setFocus()
            return
        key = waiting[0]
        asked.addWidget(label(QUESTIONS[key], "section"))
        choices = [
            button(word, partial(self.answer, step, key, value))
            for value, word in ANSWER_WORDS.items()
        ]
        asked.addLayout(row(*choices))
        choices[-1].setFocus()  # an extra button press must never record a pass
        self.ensureWidgetVisible(choices[0], 0, 80)

    def answer(self, step: str, key: str, value: bool | None) -> None:
        self.win.ctx.answer(key, value)
        self.next_question(step)

    def show_answers(self, step: str) -> None:
        _, asked = self.boxes[step]
        clear(asked)
        answers = self.win.ctx.profile.answers if self.win.ctx.profile else {}
        for key in STEPS[step]:
            if key in answers:
                asked.addWidget(label(f"{QUESTIONS[key]} {ANSWER_WORDS[answers[key]]}"))
        if any(key in answers for key in STEPS[step]):
            self.starts[step].setText("Test again")


class ResultPage(Page):
    def __init__(self, win: Window) -> None:
        super().__init__("Result", "Based on the checks and on what you saw.")
        self.win = win
        self.tv = label("", "muted")
        self.result = label("", "verdict")
        self.reason = label("", "lead")
        for widget in (self.tv, self.result, self.reason):
            self.body.addWidget(widget)
        self.save = button("Save a report", self.export)
        self.install = button("Set it up", lambda: win.go(3, focus=True), primary=True)
        self.body.addLayout(row(self.install, self.save))
        self.saved = label("", "muted")
        self.body.addWidget(self.saved)
        self.body.addWidget(label("Steps only you can do", "section"))
        frame, layout = card()
        for step in MANUAL_STEPS:
            layout.addWidget(label(step))
        self.body.addWidget(frame)
        self.body.addWidget(label("TVs tested with this PC", "section"))
        self.tvs = self.section()

    def opened(self) -> None:
        ctx = self.win.ctx
        verdict = ctx.verdict()
        self.tv.setText(ctx.profile.label if ctx.profile else "No TV identified yet")
        self.result.setText(verdict.result)
        self.reason.setText(verdict.reason)
        clear(self.tvs)
        found = all_profiles(ctx.paths)
        if not found:
            self.tvs.addWidget(label("None yet.", "muted"))
        for profile in found:
            frame, layout = card()
            layout.addWidget(label(profile.label, "cardTitle"))
            tested = f", tested {profile.tested_at}" if profile.tested_at else ""
            layout.addWidget(label(f"{profile.verdict}{tested}", "muted"))
            self.tvs.addWidget(frame)

    def export(self) -> None:
        place = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        ) or str(Path.home())
        name, _ = QFileDialog.getSaveFileName(
            self, "Save the report", str(report.default_name(Path(place))), "Text (*.txt)"
        )
        if name:
            self.write_report(Path(name))

    def write_report(self, path: Path) -> None:
        ctx = self.win.ctx
        problems = ctx.installer.problems() if ctx.installer.installed else ["Not installed."]
        text = report.build(ctx.paths, ctx.diagnosis, ctx.profile, ctx.verdict(), problems)
        try:
            write_atomic(path, text)
        except OSError as exc:
            self.saved.setText(f"Could not save the report: {exc.strerror}")
        else:
            self.saved.setText(f"Saved {path.name}. It holds no names, serials or addresses.")


class InstallPage(Page):
    def __init__(self, win: Window) -> None:
        super().__init__(
            "Set up", "Nothing changes until you press the button. Uninstall puts it all back."
        )
        self.win = win
        self.plan: Plan | None = None
        self.notice = label("", "notice")
        self.body.addWidget(self.notice)
        self.state = label("", "muted")
        self.body.addWidget(self.state)
        self.go = button("Install", self.apply, primary=True)
        self.remove = button("Uninstall", self.uninstall)
        self.body.addLayout(row(self.go, self.remove))
        self.changes = self.section()
        self.body.addWidget(label("What the TV should do", "section"))
        self.toggles: dict[str, QCheckBox] = {}
        for key, text in (
            ("on_at_wake", "Turn the TV on and show the PC when the PC wakes"),
            ("off_on_sleep", "Turn the TV off when the PC sleeps"),
            ("off_on_shutdown", "Turn the TV off when the PC shuts down (never on restart)"),
        ):
            box = QCheckBox(text)
            box.toggled.connect(lambda on, k=key: self.toggle(k, on))
            self.toggles[key] = box
            self.body.addWidget(box)
        self.body.addWidget(
            label("The TV is turned off only while it is showing this PC.", "muted")
        )

    def opened(self) -> None:
        settings = self.win.ctx.settings()
        for key, box in self.toggles.items():
            box.blockSignals(True)
            box.setChecked(getattr(settings, key))
            box.setEnabled(self.win.ctx.installer.installed and not self.win.busy)
            box.blockSignals(False)
        if not self.win.busy:
            self.refresh()

    def refresh(self) -> None:
        clear(self.changes)
        self.notice.hide()
        self.plan = None
        ctx = self.win.ctx
        installed = ctx.installer.installed
        self.remove.setVisible(installed)
        self.go.setText("Repair" if installed else "Install")
        self.go.setEnabled(False)
        if ctx.diagnosis is None:
            self.state.setText("Run the checks first, so the app knows what is needed.")
            return
        diag, method = ctx.diagnosis, ctx.profile.sleep_method if ctx.profile else "native"

        def work(_: Job) -> tuple[Plan, list[str]]:
            return ctx.installer.plan(diag, method), ctx.installer.problems()

        self.win.job(work, self.show_plan, self.state, [self.go, self.remove])

    def show_plan(self, result: tuple[Plan, list[str]]) -> None:
        plan, problems = result
        self.plan = plan
        ctx = self.win.ctx
        ctx.install_problems = problems
        self.win.changed(refresh=False)
        if problems:
            self.notice.setText("Needs repair: " + " ".join(problems))
            self.notice.show()
        if plan.blocked:
            self.go.setEnabled(False)
            self.state.setText("Cannot install yet. " + plan.blocked)
            return
        self.go.setEnabled(bool(plan.changes))
        if self.win.want_focus:
            self.win.want_focus = False
            self.go.setFocus()
        if not plan.changes:
            self.state.setText("Installed. Everything is in place.")
            return
        self.state.setText("These changes will be made:")
        if ctx.verdict().result != "Compatible" and not ctx.installer.installed:
            self.notice.setText(
                "The TV test has not confirmed everything yet. You can install anyway and "
                "uninstall later."
            )
            self.notice.show()
        if plan.note:
            self.notice.setText(plan.note)
            self.notice.show()
        for change in plan.changes:
            self.changes.addWidget(change_row(change))

    def apply(self) -> None:
        plan, ctx = self.plan, self.win.ctx
        if plan is None:
            return
        self.win.job(
            lambda _: ctx.installer.apply(plan, ctx.app_file()),
            self.applied, self.state, [self.go, self.remove],
        )

    def applied(self, warnings: list[str]) -> None:
        if warnings:
            QMessageBox.warning(self, "Installed, with a problem", "\n\n".join(warnings))
        self.opened()

    def toggle(self, key: str, on: bool) -> None:
        settings = self.win.ctx.settings()
        setattr(settings, key, on)
        settings.save(self.win.ctx.paths.settings)
        ctx = self.win.ctx
        if key in ("on_at_wake", "off_on_sleep") and ctx.installer.installed:
            # SteamOS acts on these two by itself, so its own setting has to match.
            self.win.job(lambda _: ctx.installer.match_native(), lambda _: self.opened(),
                         self.state, list(self.toggles.values()))

    def uninstall(self) -> None:
        ctx = self.win.ctx
        lines = "\n".join(
            f"- {c.what}: {c.detail}" for c in ctx.installer.uninstall_preview()
        )
        box = QMessageBox(self)
        box.setWindowTitle("Uninstall")
        box.setText("This will happen:\n\n" + lines)
        keep = QCheckBox("Keep my TV test results")
        box.setCheckBox(keep)
        yes = box.addButton("Uninstall", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            self.remove_now(keep.isChecked())

    def remove_now(self, keep: bool) -> None:
        ctx = self.win.ctx
        self.win.job(
            lambda _: ctx.installer.uninstall(keep), self.removed, self.state,
            [self.go, self.remove],
        )

    def removed(self, warnings: list[str]) -> None:
        self.win.ctx.install_problems = []
        self.opened()
        QMessageBox.information(
            self, "Uninstalled",
            "\n".join(warnings) or "Your PC is back to how it was. You can delete the download.",
        )


class UpdatePage(Page):
    def __init__(self, win: Window) -> None:
        super().__init__(
            "Updates", f"You are running version {__version__}. Updates install only if you agree."
        )
        self.win = win
        self.release: updater.Release | None = None
        self.check = button("Check for updates", self.look, primary=True)
        self.install = button("Install this update", self.get, primary=True)
        self.stop = button("Cancel", self.cancel)
        self.body.addLayout(row(self.check, self.install, self.stop))
        self.state = label("", "lead")
        self.body.addWidget(self.state)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.body.addWidget(self.bar)
        self.notes = label("", "muted")
        self.body.addWidget(self.notes)
        self.pre = QCheckBox("Include test versions")
        self.pre.toggled.connect(self.set_pre)
        self.body.addWidget(self.pre)
        self.body.addWidget(label("Stored versions", "section"))
        self.body.addWidget(
            label("The last three are kept. Going back works without internet and also restores "
                  "that version's settings and background service.", "muted")
        )
        self.stored = self.section()
        self._stop = False
        self.reset()

    def reset(self) -> None:
        for widget in (self.install, self.stop, self.bar):
            widget.hide()

    def opened(self) -> None:
        ctx = self.win.ctx
        self.pre.blockSignals(True)
        self.pre.setChecked(ctx.settings().prereleases)
        self.pre.blockSignals(False)
        if not ctx.installer.installed:
            self.check.setEnabled(False)
            self.state.setText("Install the app first. Then it can update itself.")
        elif not self.win.busy:
            self.check.setEnabled(True)
            if self.state.text().startswith("Install the app first"):
                self.state.setText("")
        clear(self.stored)
        found = ctx.installer.store.list()
        if not found:
            self.stored.addWidget(label("None yet.", "muted"))
        for item in found:
            frame, layout = card()
            layout.addWidget(label(item.version, "cardTitle"))
            if item.current:
                layout.addWidget(label("In use", "muted"))
            elif item.failed:
                layout.addWidget(label("Did not start, so it is not offered.", "muted"))
            else:
                back = button("Revert to this version", partial(self.revert, item.version))
                layout.addLayout(row(back))
            self.stored.addWidget(frame)

    def set_pre(self, on: bool) -> None:
        settings = self.win.ctx.settings()
        settings.prereleases = on
        settings.save(self.win.ctx.paths.settings)

    def look(self) -> None:
        ctx, pre = self.win.ctx, self.pre.isChecked()
        self.reset()
        self.notes.setText("")

        def work(job: Job) -> updater.Release | None:
            job.told.emit("Asking GitHub")
            return updater.newer(updater.releases(ctx.fetcher), pre)

        self.win.job(work, self.found, self.state, [self.check])

    def found(self, release: updater.Release | None) -> None:
        self.release = release
        if release is None:
            self.state.setText("You have the newest version.")
            return
        kind = " (test version)" if release.prerelease else ""
        text = f"Version {release.version}{kind} is available."
        stored = self.win.ctx.installer.store.list()
        if any(s.version == release.version and s.failed for s in stored):
            text += " It did not start on this PC last time."
        self.state.setText(text)
        self.notes.setText(release.notes)
        self.install.show()
        self.install.setFocus()

    def cancel(self) -> None:
        self._stop = True

    def get(self) -> None:
        release, ctx = self.release, self.win.ctx
        if release is None:
            return
        self._stop = False
        self.install.hide()
        self.stop.show()
        self.bar.setRange(0, 0)
        self.bar.show()

        def work(job: Job) -> None:
            job.told.emit("Downloading and checking the update")
            updater.download(
                ctx.installer.store, release, ctx.fetcher,
                lambda got, total: job.progressed.emit(got // 1024, total // 1024),
                lambda: self._stop,
            )

        job = self.win.job(work, lambda _: self.win.restart(), self.state, [self.check], self.reset)
        if job:
            job.progressed.connect(self.progress)

    def progress(self, got: int, total: int) -> None:
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(got)

    def revert(self, version: str) -> None:
        ask = QMessageBox.question(
            self, "Revert", f"Go back to version {version}? The app will restart.",
        )
        if ask == QMessageBox.StandardButton.Yes:
            self.revert_now(version)

    def revert_now(self, version: str) -> None:
        installer = self.win.ctx.installer

        def work(_: Job) -> None:
            installer.store.revert(version)
            installer.restart_service()

        self.win.job(work, lambda _: self.win.restart(), self.state, [self.check])
