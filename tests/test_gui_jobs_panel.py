# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Jobs indicator and panel of the status bar (#1926).

The log of the session's jobs is read without Qt; the indicator, the panel and their wiring to
the task service and to the Prepare page are driven headless with fake tasks.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from tether.gui.jobs_panel import elapsed_text, indicator_text
from tether.gui.tasks import JobLog, TaskCancelled, TaskOutcome, TaskRunner, TaskState


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _finished(runner: TaskRunner) -> TaskOutcome:
    task = runner.active
    assert task is not None
    task.future.exception(timeout=5)
    outcome = runner.take_finished()
    assert outcome is not None
    return outcome


# --- the log, without Qt --------------------------------------------------------------------


def test_a_job_keeps_its_name_its_count_its_time_and_its_end() -> None:
    clock, runner = _Clock(), TaskRunner()
    log = JobLog(clock=clock)
    seen: list = []
    log.subscribe(seen.append)
    gate = threading.Event()

    def work(*, progress):
        progress.report(12, 32)
        gate.wait(timeout=5)
        return "ok"

    task = runner.submit(work, reports_progress=True)
    job = log.begin("Idealizing project", task)
    try:
        assert seen == [job] and log.running == [job] and job.number == 1
        for _ in range(500):
            if job.progress_text():
                break
            threading.Event().wait(0.01)
        assert job.progress_text() == "12 of 32"
        clock.now = 107.6
        assert elapsed_text(job.elapsed(log.now())) == "0:07"
    finally:
        gate.set()
    log.end(job, _finished(runner))
    clock.now = 500.0
    assert not job.running and job.state is TaskState.DONE
    assert elapsed_text(job.elapsed(log.now())) == "0:07"  # the time stops at the end
    assert job.result_line == "Idealizing project: finished"
    assert log.unseen == 1 and job.announced
    # The ended job lets its task go, so it holds no result (a preview's frames, #1415),
    # and still shows the last count.
    assert job.task is None and job.cancel_action is None
    assert job.progress_text() == "12 of 32"
    log.mark_seen()
    assert log.unseen == 0 and seen[-1] is None
    runner.shutdown()


def test_the_first_line_posted_while_the_outcome_is_applied_is_the_result_line() -> None:
    runner, log = TaskRunner(), JobLog()
    task = runner.submit(lambda: 1)
    job = log.begin("Extraction of movie.tif", task)
    log.note_line("before: not this job's")
    with log.applying(job):
        log.note_line("Extracted 3 molecule(s) into new.tether")
        log.note_line("a second line is not the result")
    log.note_line("after: not this job's either")
    log.end(job, _finished(runner))
    assert job.result_line == "Extracted 3 molecule(s) into new.tether" and job.posted
    runner.shutdown()


def test_a_failed_job_says_why_and_offers_no_result() -> None:
    runner, log = TaskRunner(), JobLog()

    def boom():
        raise ValueError("no spots")

    task = runner.submit(boom)
    job = log.begin("Preview of movie.tif", task, go_to="prepare")
    log.end(job, _finished(runner))
    assert job.state is TaskState.FAILED
    assert job.result_line == "Preview of movie.tif failed: no spots"
    assert job.result_target is None  # only a job that is done goes to its result
    runner.shutdown()


def test_a_forgotten_job_is_cancelled_or_stopped_and_raises_no_mark() -> None:
    runner, log = TaskRunner(), JobLog()
    gate = threading.Event()
    task = runner.submit(lambda *, cancel: gate.wait(timeout=5), cancellable=True)
    cancelled = log.begin("Downloading movie.tif", task, cancel=task.cancel)
    assert cancelled.can_cancel
    assert cancelled.cancel() is True
    assert not cancelled.can_cancel  # one cancel is enough
    runner.abandon()
    log.forget(cancelled)
    gate.set()
    task.future.exception(timeout=5)
    assert cancelled.state is TaskState.CANCELLED
    assert cancelled.result_line == "Downloading movie.tif: cancelled"
    other = runner.submit(lambda: None)
    stopped = log.begin("Ranking traces", other)
    assert not stopped.can_cancel and stopped.cancel() is False
    log.forget(stopped)
    assert stopped.state is TaskState.INTERRUPTED
    assert stopped.result_line == "Ranking traces: stopped; its result is not shown"
    assert log.unseen == 0 and not cancelled.announced and not stopped.announced
    runner.shutdown()


def test_a_job_records_the_project_whose_section_its_result_is(tmp_path) -> None:
    """A section result is offered only while its job's project is open (#2063)."""
    runner, opened = TaskRunner(), {"path": tmp_path / "a.tether"}
    log = JobLog(project=lambda: opened["path"])
    fit = log.begin("Idealizing project", runner.submit(lambda: 1), go_to="curate")
    log.end(fit, _finished(runner))
    extraction = log.begin("Extraction of movie.tif", runner.submit(lambda: 2), go_to=print)
    log.end(extraction, _finished(runner))
    opened["path"] = None
    preview = log.begin("Preview of movie.tif", runner.submit(lambda: 3), go_to="prepare")
    log.end(preview, _finished(runner))
    runner.shutdown()
    assert fit.project == tmp_path / "a.tether" and preview.project is None
    # The same file by another path is the job's project; another file, or none, is not.
    assert fit.result_elsewhere(tmp_path / "x" / ".." / "a.tether") is None
    assert fit.result_elsewhere(tmp_path / "b.tether") == "a.tether"
    assert fit.result_elsewhere(None) == "a.tether"
    # A callable opens its own file, and a job of no project shows the section open now.
    assert extraction.result_elsewhere(tmp_path / "b.tether") is None
    assert preview.result_elsewhere(tmp_path / "b.tether") is None
    assert JobLog().open_project() is None


def test_the_indicator_text_counts_the_jobs() -> None:
    runner, log = TaskRunner(), JobLog()
    assert indicator_text(log) == ("Jobs", "Jobs: 0 running, 0 finished")
    gate = threading.Event()
    task = runner.submit(lambda: gate.wait(timeout=5))
    job = log.begin("Correction pass", task)
    assert indicator_text(log) == ("1 running", "Jobs: 1 running, 0 finished")
    gate.set()
    log.end(job, _finished(runner))
    assert indicator_text(log) == (
        "● finished",
        "Jobs: 0 running, 1 finished, 1 not seen yet",
    )
    log.mark_seen()
    assert indicator_text(log) == ("Jobs", "Jobs: 0 running, 1 finished")
    runner.shutdown()


def test_elapsed_text_counts_hours_from_one_hour() -> None:
    assert [elapsed_text(s) for s in (0, 59.9, 60, 3599, 3600, -3)] == [
        "0:00",
        "0:59",
        "1:00",
        "59:59",
        "1:00:00",
        "0:00",
    ]


# --- the task service records jobs ----------------------------------------------------------


class _Indicator:
    def __init__(self) -> None:
        self.cancel = None

    def start(self, name):
        pass

    def stop(self):
        pass

    def offer_cancel(self, callback):
        self.cancel = callback


@pytest.fixture
def services(qapp):
    from tether.gui.task_service import TaskService

    log = JobLog()
    made: list[TaskService] = []

    def make(indicator=None):
        made.append(TaskService(poll_ms=5, indicator=indicator, jobs=log))
        return made[-1]

    yield log, make
    for svc in made:
        svc.abandon()
        svc.shutdown()


@pytest.mark.gui
def test_a_task_with_a_name_is_a_job_and_one_without_is_not(services, qtbot) -> None:
    log, make = services
    svc = make()
    posted: list[str] = []

    def finished(outcome):
        posted.append("the window's own line")
        log.note_line(posted[-1])

    assert svc.start(lambda: 1, on_finished=lambda _o: None) is not None
    qtbot.waitUntil(lambda: not svc.busy, timeout=5000)
    assert log.jobs == []
    assert svc.start(lambda: 2, label="Correction pass", on_finished=finished) is not None
    (job,) = log.jobs
    assert job.running and job.cancel_action is None  # not cancellable: no Cancel
    qtbot.waitUntil(lambda: not svc.busy, timeout=5000)
    assert job.state is TaskState.DONE and job.result_line == "the window's own line"


@pytest.mark.gui
def test_the_job_cancels_with_the_window_s_own_cancel(services, qtbot) -> None:
    log, make = services
    indicator = _Indicator()
    svc = make(indicator)
    own: list[str] = []

    def cancel_and_forget():
        own.append("cancel")
        svc.cancel()
        svc.abandon()

    def work(*, cancel):
        while not cancel.cancelled:
            threading.Event().wait(0.01)

    svc.start(
        work,
        label="Downloading movie.tif",
        on_finished=lambda _o: None,
        cancellable=True,
        cancel=cancel_and_forget,
    )
    (job,) = log.jobs
    assert indicator.cancel is cancel_and_forget and job.cancel_action is cancel_and_forget
    assert job.cancel() is True
    assert own == ["cancel"] and not svc.busy
    assert (
        job.state is TaskState.CANCELLED and job.result_line == "Downloading movie.tif: cancelled"
    )


# --- the indicator and the panel ------------------------------------------------------------


def _fake_job(*, count: int = 32, cancellable: bool = True):
    """A fake task: it reports 12 of ``count`` steps, then waits for a cancel or a release."""
    release = threading.Event()

    def work(*, cancel=None, progress):
        progress.report(12, count)
        while not release.is_set():
            if cancel is not None:
                cancel.raise_if_cancelled()
            threading.Event().wait(0.01)
        return "done"

    return work, release


@pytest.fixture
def jobs_window(qtbot, services):
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.jobs_panel import JobsIndicator, JobsPanel

    log, make = services
    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    sections: list[str] = []
    posted: list[str] = []
    panel = JobsPanel(log, window, open_section=sections.append, post=posted.append)
    indicator = JobsIndicator(log, panel)
    window.statusBar().addPermanentWidget(indicator)
    yield log, make, panel, indicator, sections, posted
    panel.close()


@pytest.mark.gui
@pytest.mark.parametrize(
    ("name", "go_to"),
    [
        ("Preview of movie.tif", "prepare"),
        ("Extraction of movie.tif", "file"),
        ("Idealizing project", "curate"),
    ],
)
def test_each_job_shows_its_progress_its_time_and_a_working_cancel(
    jobs_window, qtbot, name, go_to
) -> None:
    log, make, panel, indicator, _sections, posted = jobs_window
    svc = make()
    work, release = _fake_job()
    opened: list[str] = []
    target = (lambda: opened.append("new.tether")) if go_to == "file" else go_to
    outcomes: list[TaskOutcome] = []
    try:
        svc.start(
            work,
            label=name,
            on_finished=outcomes.append,
            cancellable=True,
            reports_progress=True,
            go_to=target,
        )
        assert indicator.text() == "1 running"
        assert "1 running" in indicator.accessibleName()
        indicator.click()
        assert panel.isVisible()
        qtbot.waitUntil(lambda: panel.rows()[0][1] == "12 of 32", timeout=5000)
        job_name, _progress, elapsed, result = panel.rows()[0]
        assert job_name == name and elapsed.startswith("0:0") and result == "Running…"
        cancel = panel.cancel_button(0)
        assert not cancel.isHidden() and cancel.isEnabled()
        assert cancel.accessibleName() == f"Cancel {name}"
        assert panel.result_button(0).isHidden()
        cancel.click()
        qtbot.waitUntil(lambda: not svc.busy, timeout=5000)
    finally:
        release.set()
    assert outcomes[0].state is TaskState.CANCELLED
    assert panel.rows()[0][3] == f"{name}: cancelled"
    assert posted == [f"{name}: cancelled"]  # the outcome posted no line: the panel does
    assert panel.cancel_button(0).isHidden() is False and not panel.cancel_button(0).isEnabled()
    assert panel.result_button(0).isHidden()  # a cancelled job has no result
    assert opened == []


@pytest.mark.gui
def test_the_name_of_cancel_says_cancelling_until_the_job_ends(jobs_window, qtbot) -> None:
    """A screen reader reads the accessible name, so it changes with the text (#2574)."""
    _log, make, panel, *_ = jobs_window
    svc, other = make(), make()
    started, release = threading.Event(), threading.Event()

    def slow_to_stop(*, cancel):
        started.set()
        release.wait(timeout=5)
        cancel.raise_if_cancelled()

    try:
        svc.start(slow_to_stop, label="Fit of A", on_finished=lambda _o: None, cancellable=True)
        assert started.wait(timeout=5)
        panel.show_jobs()
        cancel = panel.cancel_button(0)
        assert (cancel.text(), cancel.accessibleName()) == ("Cancel", "Cancel Fit of A")
        cancel.click()
        assert svc.busy  # the work has not read its token yet
        assert (cancel.text(), cancel.accessibleName()) == ("Cancelling…", "Cancelling Fit of A")
        # A tick of the clock does not write the name again: it leaves another one in place.
        cancel.setAccessibleName("not written again")
        panel._tick.timeout.emit()
        assert cancel.accessibleName() == "not written again"
        # Another job starts: the panel builds its rows again, the new job first.
        other.start(lambda: 1, label="Fit of B", on_finished=lambda _o: None, cancellable=False)
        cancel = panel.cancel_button(1)
        assert (cancel.text(), cancel.accessibleName()) == ("Cancelling…", "Cancelling Fit of A")
    finally:
        release.set()
    qtbot.waitUntil(lambda: not svc.busy and not other.busy, timeout=5000)
    assert (cancel.text(), cancel.accessibleName()) == ("Cancel", "Cancel Fit of A")


@pytest.mark.gui
def test_a_finished_job_keeps_its_result_and_goes_to_it(jobs_window, qtbot) -> None:
    log, make, panel, indicator, sections, posted = jobs_window
    svc = make()
    opened: list[str] = []
    for name, target in (
        ("Idealizing project", "curate"),
        ("Extraction of movie.tif", lambda: opened.append("new.tether")),
    ):
        work, release = _fake_job(cancellable=False)
        release.set()

        def finished(outcome, name=name):
            log.note_line(f"{name} done: the window's line")

        svc.start(work, label=name, on_finished=finished, reports_progress=True, go_to=target)
        qtbot.waitUntil(lambda: not svc.busy, timeout=5000)
    assert posted == []  # each outcome posted its own line
    assert indicator.text() == "● finished"
    assert indicator.accessibleName() == "Jobs: 0 running, 2 finished, 2 not seen yet"
    indicator.click()
    assert indicator.text() == "Jobs"  # opening the panel clears the mark
    rows = panel.rows()
    assert [row[0] for row in rows] == ["Extraction of movie.tif", "Idealizing project"]
    assert rows[0][3] == "Extraction of movie.tif done: the window's line"
    assert panel.cancel_button(0).isHidden()  # not cancellable: no Cancel at all
    for row in (0, 1):
        assert not panel.result_button(row).isHidden()
    panel.result_button(0).click()
    panel.result_button(1).click()
    assert opened == ["new.tether"] and sections == ["curate"]


@pytest.mark.gui
def test_go_to_result_waits_for_the_project_of_its_section(qtbot, tmp_path) -> None:
    """While another project is open, a section result is disabled and names its project."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.jobs_panel import JobsPanel, elsewhere_text

    runner, opened = TaskRunner(), {"path": tmp_path / "a.tether"}
    log = JobLog(project=lambda: opened["path"])
    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    sections: list[str] = []
    panel = JobsPanel(log, window, open_section=sections.append)
    try:
        job = log.begin("Idealizing project", runner.submit(lambda: 1), go_to="curate")
        log.end(job, _finished(runner))
        go = panel.result_button(0)
        assert go.isEnabled() and go.toolTip() == ""
        opened["path"] = tmp_path / "b.tether"
        panel.refresh()
        go = panel.result_button(0)
        assert not go.isHidden() and not go.isEnabled()
        assert go.toolTip() == elsewhere_text("a.tether") == go.accessibleDescription()
        assert "a.tether" in go.toolTip()
        assert panel.go_to_result(job) is False and sections == []
        opened["path"] = tmp_path / "a.tether"
        panel.refresh()
        go = panel.result_button(0)
        assert go.isEnabled() and go.toolTip() == ""
        go.click()
        assert sections == ["curate"]
    finally:
        panel.close()
        runner.shutdown()


@pytest.mark.gui
def test_the_indicator_is_reached_by_keyboard(jobs_window, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    _log, _make, panel, indicator, _sections, _posted = jobs_window
    assert indicator.focusPolicy() & QtCore.Qt.FocusPolicy.TabFocus
    assert indicator.accessibleName() == "Jobs: 0 running, 0 finished"
    indicator.window().show()
    qtbot.keyClick(indicator, QtCore.Qt.Key.Key_Space)
    assert panel.isVisible()
    assert panel.empty_label.isVisible() and not panel.table.isVisible()


@pytest.mark.gui
def test_the_indicator_shows_the_keyboard_focus_in_each_theme(jobs_window, qtbot) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui import theme

    _log, _make, _panel, indicator, _sections, _posted = jobs_window
    theme.install()
    window = indicator.window()
    field = QtWidgets.QLineEdit()
    window.setCentralWidget(field)
    plain = QtWidgets.QPushButton(indicator.text(), window)
    plain.setFlat(True)
    plain.hide()
    window.show()
    window.activateWindow()
    for name in theme.THEME_NAMES:
        # theme.set_mode would restyle each widget that earlier tests left: seconds a call.
        for button in (indicator, plain):
            button.setPalette(theme._palette(theme.theme(name)))
        field.setFocus()
        qtbot.waitUntil(field.hasFocus)
        size, without = indicator.size(), indicator.grab().toImage()
        plain.resize(size)
        assert without == plain.grab().toImage(), name  # no focus: a flat button of Qt
        qtbot.keyClick(field, QtCore.Qt.Key.Key_Tab)
        assert indicator.hasFocus()
        assert indicator.grab().toImage() != without, name
        assert indicator.size() == size


# --- the Prepare page's preview and extraction are jobs -------------------------------------


@pytest.fixture
def prepare_page(qtbot, services):
    from tether.gui.extraction import ExtractionSection

    log, _make = services
    messages: list[str] = []
    opened: list[Path] = []
    page = ExtractionSection(
        status=lambda text: (messages.append(text), log.note_line(text)),
        open_project=opened.append,
        jobs=log,
        section="prepare",
    )
    qtbot.addWidget(page.widget)
    yield page, log, opened
    page.close()


@pytest.mark.gui
def test_a_preview_and_an_extraction_of_the_page_are_jobs(
    prepare_page, qtbot, tmp_path, monkeypatch
) -> None:
    import tether.services as services_module
    from tether.services import preview as preview_service

    page, log, opened = prepare_page
    gate = threading.Event()

    def fake_preview(movie, options, **kwargs):
        gate.wait(timeout=5)
        raise RuntimeError("no spots")

    def fake_run(request, **_observers):
        raise RuntimeError("disk full")

    monkeypatch.setattr(preview_service, "run_preview", fake_preview)
    monkeypatch.setattr(services_module, "run", fake_run)
    page.set_movie(tmp_path / "movie.tif")
    try:
        assert page.preview() is True
        (preview,) = log.running
        assert preview.name == "Preview of movie.tif" and preview.go_to == "prepare"
    finally:
        gate.set()
    qtbot.waitUntil(lambda: not page.busy, timeout=5000)
    assert preview.state is TaskState.FAILED
    assert preview.result_line == "Preview failed: no spots"  # the page's own line
    page.set_condition("WT")  # Extract… needs a condition name (#1951)
    assert page.extract(tmp_path / "new.tether") is True
    qtbot.waitUntil(lambda: not page.busy, timeout=5000)
    extraction = log.jobs[-1]
    assert extraction.name == "Extraction of movie.tif"
    assert extraction.result_line == "Extraction failed: disk full"
    assert extraction.cancellable  # with a Cancel, as the preview (#354)
    extraction.go_to()  # Go to result opens the project the extraction writes
    assert opened == [tmp_path / "new.tether"]


# --- the window: a project idealization is a job with its count and its Cancel ---------------


@pytest.mark.gui
def test_the_window_lists_a_project_fit_and_its_cancel_stops_it(
    qapp, qtbot, tmp_path, monkeypatch
) -> None:
    import re

    import numpy as np

    pytest.importorskip("h5py")
    from _analysis_store import build_store_with_channels
    from test_shell_idealize_project import _Sidecar  # its fake sidecar, held by a gate
    from tether.gui.idealize_project import ProjectFit
    from tether.gui.shell import TetherShell
    from tether.idealize.supervisor import ProbeResult
    from tether.services import idealize as idealize_service

    sidecar = _Sidecar()
    gate = sidecar.gate = threading.Event()
    started = sidecar.started
    monkeypatch.setattr(idealize_service, "_runner", sidecar)
    monkeypatch.setattr(idealize_service, "_probe", lambda _s: ProbeResult(True, "fake"))
    monkeypatch.setattr(idealize_service, "sidecar_problem", lambda *_args: None)
    rng = np.random.default_rng(3)
    project, keys = build_store_with_channels(
        tmp_path, rng.uniform(400.0, 800.0, size=(2, 24)), rng.uniform(200.0, 600.0, size=(2, 24))
    )
    project.accept(keys[0])
    shell = TetherShell()
    qtbot.addWidget(shell.window)
    try:
        assert shell.load_project(project.path) is not None
        assert shell.idealize_project(ProjectFit())
        try:
            qtbot.waitUntil(started.is_set, timeout=5000)
            assert shell.jobs_indicator.text() == "1 running"
            shell.jobs_indicator.click()
            panel = shell.jobs_panel
            assert panel.isVisible()
            qtbot.waitUntil(
                lambda: bool(re.fullmatch(r"\d+ of \d+", panel.rows()[0][1])), timeout=5000
            )
            name, _progress, elapsed, _result = panel.rows()[0]
            assert name == "Idealizing project" and re.fullmatch(r"\d+:\d\d", elapsed)
            panel.cancel_button(0).click()
        finally:
            gate.set()
        qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
        (job,) = shell.jobs.jobs
        assert job.state is TaskState.CANCELLED
        assert job.result_line == "Idealize project cancelled: the project is unchanged"
        assert shell.status_message == job.result_line  # one line, the window's own
        assert panel.rows()[0][3] == job.result_line
    finally:
        shell.close()


@pytest.mark.gui
def test_a_closed_window_cancels_an_extraction_but_no_other_job(
    qapp, qtbot, tmp_path, monkeypatch
) -> None:
    """#2585: whichever action started the extraction. One that ended is left as it is.

    The project fit goes to its end, also when an extraction ran before it in the window.
    """
    from types import SimpleNamespace

    pytest.importorskip("h5py")
    from test_shell_idealize_project import _Sidecar, _store
    from tether.gui.idealize_project import ProjectFit
    from tether.gui.shell import TetherShell
    from tether.idealize.supervisor import ProbeResult
    from tether.project import lock
    from tether.services import idealize as idealize_service

    sidecar = _Sidecar()
    gate = sidecar.gate = threading.Event()
    monkeypatch.setattr(idealize_service, "_runner", sidecar)
    monkeypatch.setattr(idealize_service, "_probe", lambda _s: ProbeResult(True, "fake"))
    monkeypatch.setattr(idealize_service, "sidecar_problem", lambda *_args: None)
    project, _keys = _store(tmp_path)
    added = SimpleNamespace(reconciliation=None)
    tokens: list = []

    def extraction(_guard, *, cancel, progress):  # the write itself is a stand-in
        tokens.append(cancel)
        started.set()
        assert gate.wait(timeout=20)
        cancel.raise_if_cancelled()
        return added

    def open_window():
        shell = TetherShell()
        qtbot.addWidget(shell.window)
        assert shell.load_project(project.path) is not None
        return shell

    def released() -> bool:
        return lock.read_lock(project.path) is None

    # A window that closes during the extraction.
    started = threading.Event()
    shell = open_window()
    try:
        task = shell.publish_extraction("Extraction", extraction, lambda _end: "ended")
        assert started.wait(timeout=20)
        shell.close()
        assert task.cancel_requested and not task.done and not released()
    finally:
        gate.set()
        shell.close()
    with pytest.raises(TaskCancelled):
        task.future.result(timeout=20)
    qtbot.waitUntil(released, timeout=10_000)

    # A window that closes during a project fit, after an extraction that ended.
    shell = open_window()
    try:
        ended = shell.publish_extraction("Extraction", extraction, lambda _end: "ended")
        qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=20_000)
        gate.clear()
        assert shell.idealize_project(ProjectFit())
        fit = shell._idealize_future
        assert sidecar.started.wait(timeout=20)
        shell.close()
        assert not fit.done() and not released()
    finally:
        gate.set()
        shell.close()
    fit.result(timeout=20)  # no TaskCancelled
    assert ended.future.result() is added and not tokens[1].cancelled
    qtbot.waitUntil(released, timeout=10_000)


@pytest.mark.gui
@pytest.mark.parametrize("reopen_as", ["first.tether", "hard-link.tether"])
def test_the_window_offers_a_fit_s_result_only_while_its_project_is_open(
    qapp, qtbot, tmp_path, monkeypatch, reopen_as
) -> None:
    """Steps of #2063: fit project A, open project B, then open A again.

    A hard link to A is A as well (#2084).
    """
    pytest.importorskip("h5py")
    from test_shell_idealize_project import _Sidecar, _store
    from tether.gui.idealize_project import ProjectFit
    from tether.gui.jobs_panel import elsewhere_text
    from tether.gui.shell import TetherShell
    from tether.idealize.supervisor import ProbeResult
    from tether.services import idealize as idealize_service

    monkeypatch.setattr(idealize_service, "_runner", _Sidecar())
    monkeypatch.setattr(idealize_service, "_probe", lambda _s: ProbeResult(True, "fake"))
    monkeypatch.setattr(idealize_service, "sidecar_problem", lambda *_args: None)
    first, _keys = _store(tmp_path, name="first.tether")
    second, _keys = _store(tmp_path, name="second.tether")
    shell = TetherShell()
    qtbot.addWidget(shell.window)
    try:
        assert shell.load_project(first.path) is not None
        assert shell.idealize_project(ProjectFit())
        qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
        (job,) = shell.jobs.jobs
        assert job.state is TaskState.DONE and job.project == Path(first.path)
        # Linked after the fit: the fit replaces the file, so an earlier link names the old one.
        reopened = tmp_path / reopen_as
        if not reopened.exists():
            try:
                os.link(first.path, reopened)
            except OSError:
                pytest.skip("this file system cannot make a hard link")
        panel = shell.jobs_panel
        shell.jobs_indicator.click()
        assert panel.result_button(0).isEnabled()
        assert shell.load_project(second.path) is not None
        go = panel.result_button(0)
        assert not go.isHidden() and not go.isEnabled()
        assert go.toolTip() == elsewhere_text("first.tether")
        shell.set_section("prepare")
        assert panel.go_to_result(job) is False and shell.section == "prepare"
        assert shell.close_project()
        assert not panel.result_button(0).isEnabled()  # no project open: still not offered
        assert shell.load_project(reopened) is not None
        go = panel.result_button(0)
        assert go.isEnabled() and go.toolTip() == ""
        shell.set_section("prepare")
        go.click()
        assert shell.section == "curate"
    finally:
        shell.close()


@pytest.mark.gui
def test_the_panel_cancels_a_preview_as_the_page_s_own_cancel_does(
    prepare_page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.services import preview as preview_service

    page, log, _opened = prepare_page
    gate, closed = threading.Event(), threading.Event()

    class _Reader:
        def close(self):
            closed.set()

    def fake_preview(movie, options, **kwargs):
        gate.wait(timeout=5)
        return _Reader(), None

    monkeypatch.setattr(preview_service, "run_preview", fake_preview)
    page.set_movie(tmp_path / "movie.tif")
    try:
        assert page.preview() is True
        (job,) = log.running
        assert job.can_cancel and not page.preview_button.isEnabled()
        assert job.cancel() is True
        # The page is free at once, as after its own Cancel (#1948), and the job has ended.
        assert not page.busy and page.preview_button.isEnabled()
        assert job.state is TaskState.CANCELLED
        assert job.result_line == "Preview of movie.tif: cancelled"
    finally:
        gate.set()
    qtbot.waitUntil(closed.is_set, timeout=5000)  # the cancelled preview closes its movie
