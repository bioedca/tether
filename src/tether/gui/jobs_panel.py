# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The **Jobs** indicator of the status bar and the panel of the session's jobs (#1926).

Long work of the window, such as a preview, an extraction or a project idealization, runs as a
background task ([`TaskService`][tether.gui.task_service.TaskService]). Each task that has a
name is a job of the session in one [`JobLog`][tether.gui.tasks.JobLog], and this module shows
that log:

* `JobsIndicator` sits at the right of the status bar. It reads **Jobs** while nothing has
  run, `1 running` while jobs run, and `● finished` once a job has ended that the user has not
  seen yet. Its accessible name carries both counts. A click, or Space on it, opens the panel.
* `JobsPanel` lists each job of the session: what it is, how far it is (`12 of 32`), its
  elapsed time, **Cancel**, its result line, and **Go to result** where the result is a
  section or a file. A job that ends with no line of its own in the status bar gets one line
  there, so every job's end is said once. A section is a section of the project open now, so
  the **Go to result** of a section of another project is disabled, and its tooltip names that
  project, until it opens again (#2063).

The panel only reads the log. **Cancel** calls the same cancel as the window's own **Cancel**
for that task, and nothing here starts, stops or changes a task.

Qt is imported when one of the two classes is first used, as in the rest of
[`tether.gui`][].
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from tether.gui.tasks import Job, JobLog

# The two widget classes are defined on first use by the module __getattr__ below.
__all__ = [  # noqa: F822
    "COLUMNS",
    "JobsIndicator",
    "JobsPanel",
    "elapsed_text",
    "elsewhere_text",
    "indicator_text",
]

#: The columns of the panel's table, in order.
COLUMNS = ("Job", "Progress", "Elapsed", "Result", "", "")

#: The mark of the indicator while a finished job has not been seen.
MARK = "●"

_TICK_MS = 1000  # how often an open panel updates the progress and the elapsed times


def elapsed_text(seconds: float) -> str:
    """Return ``seconds`` as ``m:ss``, or as ``h:mm:ss`` from one hour on.

    Examples
    --------
    >>> from tether.gui.jobs_panel import elapsed_text
    >>> elapsed_text(7.6), elapsed_text(125), elapsed_text(3725)
    ('0:07', '2:05', '1:02:05')
    """
    whole = int(max(0.0, seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def elsewhere_text(project: str) -> str:
    """Return the tooltip of a **Go to result** whose result is in ``project`` (#2063).

    Examples
    --------
    >>> from tether.gui.jobs_panel import elsewhere_text
    >>> elsewhere_text("a.tether")
    'The result is in the project a.tether. Open a.tether to go to it.'
    """
    return f"The result is in the project {project}. Open {project} to go to it."


def indicator_text(log: JobLog) -> tuple[str, str]:
    """Return the text and the accessible name of the **Jobs** indicator for ``log``.

    Examples
    --------
    >>> from tether.gui.jobs_panel import indicator_text
    >>> from tether.gui.tasks import JobLog
    >>> indicator_text(JobLog())
    ('Jobs', 'Jobs: 0 running, 0 finished')
    """
    running = len(log.running)
    finished = len(log.jobs) - running
    name = f"Jobs: {running} running, {finished} finished"
    if running:
        return f"{running} running", name
    if log.unseen:
        return f"{MARK} finished", f"{name}, {log.unseen} not seen yet"
    return "Jobs", name


def __getattr__(name: str) -> Any:
    if name in ("JobsIndicator", "JobsPanel"):
        return _widget_classes()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@cache
def _widget_classes() -> dict[str, type]:
    """Define the Qt widget classes on first use (Qt is imported here, not at import)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui import theme

    class JobsPanel(QtWidgets.QDialog):
        """The window's **Jobs** panel: every job of the session, newest first.

        Parameters
        ----------
        log : JobLog
            The jobs to show; the panel follows the log.
        parent : QWidget, optional
            The window the panel belongs to.
        open_section : callable, optional
            Called with a section id when **Go to result** names a section.
        post : callable, optional
            Called with one status-bar line when a job ends whose outcome posted none.
        """

        def __init__(
            self,
            log: JobLog,
            parent: Any = None,
            *,
            open_section: Callable[[str], object] | None = None,
            post: Callable[[str], object] | None = None,
        ) -> None:
            super().__init__(parent)
            self._log = log
            self._open_section = open_section
            self._post = post
            self._shown_jobs: list[Job] = []
            self._buttons: list[tuple[Any, Any]] = []
            self.setWindowTitle("Jobs")
            self.setAccessibleName("Jobs")
            self.setModal(False)
            layout = QtWidgets.QVBoxLayout(self)
            self._empty = QtWidgets.QLabel("No job has run in this session.")
            layout.addWidget(self._empty)
            self._table = QtWidgets.QTableWidget(0, len(COLUMNS))
            self._table.setAccessibleName("Jobs of this session")
            self._table.setHorizontalHeaderLabels(list(COLUMNS))
            self._table.verticalHeader().setVisible(False)
            self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
            self._table.setTabKeyNavigation(False)  # Tab leaves the table (#2141)
            self._table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
            self._table.setWordWrap(True)
            header = self._table.horizontalHeader()
            header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
            layout.addWidget(self._table, 1)
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(self.close)
            layout.addWidget(buttons)
            self.resize(720, 280)
            self._tick = QtCore.QTimer(self)
            self._tick.setInterval(_TICK_MS)
            self._tick.timeout.connect(self._update_times)
            log.subscribe(self._on_log)
            self.refresh()

        @property
        def table(self) -> QtWidgets.QTableWidget:
            """The table of jobs: one row each, newest first."""
            return self._table

        @property
        def empty_label(self) -> QtWidgets.QLabel:
            """The line shown while no job has run."""
            return self._empty

        def rows(self) -> list[tuple[str, ...]]:
            """Return the text of each row, newest first: job, progress, elapsed time, result."""
            table = self._table
            return [
                tuple(
                    "" if table.item(row, column) is None else table.item(row, column).text()
                    for column in range(4)
                )
                for row in range(table.rowCount())
            ]

        def cancel_button(self, row: int) -> QtWidgets.QPushButton:
            """Return the **Cancel** of row ``row``."""
            return self._buttons[row][0]

        def result_button(self, row: int) -> QtWidgets.QPushButton:
            """Return the **Go to result** of row ``row``."""
            return self._buttons[row][1]

        def show_jobs(self) -> None:
            """Show the panel and raise it; the finished jobs count as seen."""
            self.refresh()
            self.show()
            self.raise_()
            self.activateWindow()
            self._log.mark_seen()

        def refresh(self) -> None:
            """Rebuild the rows from the log."""
            jobs = list(reversed(self._log.jobs))
            self._shown_jobs = jobs
            table = self._table
            table.setRowCount(len(jobs))
            self._buttons = []
            for row, job in enumerate(jobs):
                for column in range(4):
                    table.setItem(row, column, QtWidgets.QTableWidgetItem())
                cancel = QtWidgets.QPushButton("Cancel")
                cancel.setAccessibleName(f"Cancel {job.name}")
                cancel.clicked.connect(lambda _checked=False, j=job: self._cancel(j))
                go = QtWidgets.QPushButton("Go to result")
                go.setAccessibleName(f"Go to the result of {job.name}")
                go.clicked.connect(lambda _checked=False, j=job: self.go_to_result(j))
                # Each button sits in a cell widget of its own: the view shows a cell widget
                # whenever it lays the rows out, so only a button inside one stays hidden.
                for column, button in ((4, cancel), (5, go)):
                    cell = QtWidgets.QWidget()
                    cell_layout = QtWidgets.QHBoxLayout(cell)
                    cell_layout.setContentsMargins(2, 0, 2, 0)
                    cell_layout.addWidget(button)
                    table.setCellWidget(row, column, cell)
                self._buttons.append((cancel, go))
            self._empty.setVisible(not jobs)
            table.setVisible(bool(jobs))
            self._update_times()

        def go_to_result(self, job: Job) -> bool:
            """Open the result of ``job``, as its **Go to result** does; return whether it did.

            A section of a project that is not open now is not opened (#2063).
            """
            target = job.result_target
            if target is None or job.result_elsewhere(self._log.open_project()) is not None:
                return False
            if callable(target):
                target()
            elif self._open_section is not None:
                self._open_section(target)
            else:
                return False
            return True

        def _cancel(self, job: Job) -> None:
            job.cancel()
            self._update_times()

        def _update_times(self) -> None:
            now = self._log.now()
            open_project = self._log.open_project()
            table = self._table
            for row, job in enumerate(self._shown_jobs):
                texts = (
                    job.name,
                    job.progress_text() or ("running" if job.running else ""),
                    elapsed_text(job.elapsed(now)),
                    "Running…" if job.running else job.result_line,
                )
                for column, text in enumerate(texts):
                    item = table.item(row, column)
                    if item is not None and item.text() != text:
                        # QTableWidgetItem text is plain text: a file name is never markup.
                        item.setText(text)
                        item.setToolTip(text)
                cancel, go = self._buttons[row]
                cancel.setVisible(job.cancellable)
                cancel.setEnabled(job.can_cancel)
                stopping = job.running and job.task is not None and job.task.cancel_requested
                text = "Cancelling…" if stopping else "Cancel"
                if cancel.text() != text:
                    # A screen reader reads the name, not the text (#2574).
                    cancel.setText(text)
                    cancel.setAccessibleName(f"{text.rstrip('…')} {job.name}")
                go.setVisible(job.result_target is not None)
                # A section shows the project open now: one of another project waits for it.
                elsewhere = job.result_elsewhere(open_project)
                why = "" if elsewhere is None else elsewhere_text(elsewhere)
                go.setEnabled(elsewhere is None)
                if go.toolTip() != why:
                    go.setToolTip(why)
                    go.setAccessibleDescription(why)
            if self._log.running and self.isVisible():
                self._tick.start()
            else:
                self._tick.stop()

        def _on_log(self, job: Job | None) -> None:
            if job is None:  # the finished jobs were seen: nothing in a row changed
                return
            if not job.running and job.announced and not job.posted and self._post is not None:
                self._post(job.result_line)
            if job not in self._shown_jobs:
                self.refresh()
            else:
                self._update_times()
            if not job.running and self.isVisible():
                self._log.mark_seen()

        def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
            super().showEvent(event)
            self._update_times()

        def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
            self._tick.stop()
            super().hideEvent(event)

    class JobsIndicator(theme.focus_button_class()):
        """The **Jobs** button at the right of the status bar; it opens the `JobsPanel`.

        A push button keeps Space and Enter from the curation keys (#832) and is in the tab
        order, so the keyboard reaches it. It is flat, so it draws its own focus line
        ([`focus_button_class`][tether.gui.theme.focus_button_class], #2510).

        Parameters
        ----------
        log : JobLog
            The jobs to count; the button follows the log.
        panel : JobsPanel
            The panel a click opens.
        """

        def __init__(self, log: JobLog, panel: JobsPanel, parent: Any = None) -> None:
            super().__init__(parent)
            self._log = log
            self._panel = panel
            self.setFlat(True)
            self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
            self.setToolTip("Show the running and finished jobs of this session")
            self.clicked.connect(panel.show_jobs)
            log.subscribe(lambda _job: self.refresh())
            self.refresh()

        @property
        def panel(self) -> JobsPanel:
            """The panel a click opens."""
            return self._panel

        def refresh(self) -> None:
            """Show the counts of the log now."""
            text, name = indicator_text(self._log)
            self.setText(text)
            self.setAccessibleName(name)

    classes: dict[str, type] = {"JobsPanel": JobsPanel, "JobsIndicator": JobsIndicator}
    for name, cls in classes.items():
        cls.__module__ = __name__
        cls.__qualname__ = name
    return classes
