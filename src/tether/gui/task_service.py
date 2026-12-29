# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Qt adapter of the background tasks of the window (#343).

[`TaskService`][] runs the work of a long action on the one worker thread of a
[`TaskRunner`][tether.gui.tasks.TaskRunner], and keeps the window live while it runs:

* it sets the wait cursor and starts the busy indicator when a task starts;
* a ``QTimer`` on the main thread polls the task, so no Qt object is touched from the worker;
* while it runs, the indicator shows the task's progress when the task reports it, and a
  **Cancel** button when the task can be cancelled (#627). After a cancel from any place, such
  as the **Jobs** panel, that button says that the task is being cancelled (#2535);
* when the task finishes, it stops the timer, restores the cursor, stops the indicator and
  calls ``on_finished`` with the [`TaskOutcome`][tether.gui.tasks.TaskOutcome], on the main
  thread;
* with a [`JobLog`][tether.gui.tasks.JobLog], a task that has a name is a job of the session
  from its start to its end, for the **Jobs** panel (#1926). The log reads the task and
  changes nothing about how it runs.

The caller decides what the result means, for example that a result for a molecule that is no
longer selected is not drawn. A task that
[`TaskService.abandon`][tether.gui.task_service.TaskService.abandon] forgets keeps running. Its
future settles later, and a caller that holds a lock for the task waits on that future.

**The garbage collector stays on the main thread** (#2489). Python runs it on the thread that
makes the object that makes it due. On a worker thread it can destroy a Qt object: that takes
Qt's lock for signals and then waits for Python's interpreter lock. A main thread that connects
a signal at that moment holds the second and waits for the first, so both wait for good. While
work runs, [`collect_on_main_thread`][] therefore turns the automatic collections off and makes
them from a timer of the main thread.
"""

from __future__ import annotations

import gc
import threading
import time
from typing import TYPE_CHECKING, Any

from tether.gui.tasks import BackgroundTask, TaskOutcome, TaskRunner

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future

    from tether.gui.tasks import Job, JobLog

__all__ = ["TaskService", "collect_on_main_thread"]

#: How often the main thread looks whether a collection is due while work runs.
_COLLECT_MS = 100
#: The least time from the start of the work, or from the last pass over all objects, to the next
#: such pass. With 5,000 molecules open, one stops the window for about half a second. Python's own
#: rule waits until the objects have grown by a quarter, but it does not give that number.
_FULL_PASS_S = 60.0


class _MainThreadCollector:
    """Run Python's garbage collector from a main-thread timer while other threads work."""

    def __init__(self) -> None:
        self._working: list[threading.Event] = []  # one for each piece of work, set at its end
        self._timer: Any = None
        self._was_on = False
        self._full_from = 0.0

    def hold(self) -> Callable[[], None]:
        if self._timer is None:
            from pyqtgraph.Qt import QtCore

            self._was_on = gc.isenabled()
            gc.disable()
            self._full_from = time.monotonic() + _FULL_PASS_S
            self._timer = QtCore.QTimer()
            self._timer.setInterval(_COLLECT_MS)
            self._timer.timeout.connect(self.check)
            self._timer.start()
        ended = threading.Event()
        self._working.append(ended)
        return ended.set

    def check(self) -> None:
        """Collect what is due, and restore the setting when no work runs any more."""
        if self._was_on:
            self._collect()
        # A worker still runs a few lines after it said that its work ended, so the setting
        # waits for the look after the one that finds the last work ended.
        seen, self._working = self._working, [w for w in self._working if not w.is_set()]
        if seen or self._timer is None:
            return
        self._timer.stop()
        self._timer = None
        if self._was_on:
            gc.enable()

    def _collect(self) -> None:
        limits, counts = gc.get_threshold(), gc.get_count()
        if not limits[0] or counts[0] <= limits[0]:  # a limit of 0 turns the collector off
            return
        if counts[2] > limits[2] and time.monotonic() >= self._full_from:
            gc.collect()
            self._full_from = time.monotonic() + _FULL_PASS_S
        else:
            gc.collect(1 if counts[1] > limits[1] else 0)


_collector = _MainThreadCollector()


def collect_on_main_thread() -> Callable[[], None]:
    """Keep the garbage collector on the main thread until the returned function is called.

    Call it on the main thread, before the work starts on another thread, and call what it
    returns when the work ends. That function can be called on any thread, and more than once.
    Several pieces of work can run at the same time: the collector gets the setting it had
    before the first of them, on the main thread, after the last one ends.

    Returns
    -------
    callable
        Says that the work has ended. It holds nothing of the work or of its result.
    """
    return _collector.hold()


class TaskService:
    """Run one background task at a time and apply its outcome on the main thread.

    Create it on the main thread, after the ``QApplication``.

    Parameters
    ----------
    poll_ms : int
        The interval of the main-thread poll, in milliseconds.
    indicator : object, optional
        The busy indicator, an object with ``start(name)`` and ``stop()`` such as
        the busy indicator of [`tether.gui.indicators`][]. When it also has
        ``offer_cancel(callback)`` and ``set_progress(fraction)``, the service offers the
        cancel of a cancellable task and shows the progress of a task that reports it. When it
        has ``show_cancelling()``, each poll calls it while a task that was asked to stop
        still runs. The default is ``None``, no indicator. The indicator is this service's own:
        a second service that drove it too would replace the name and the **Cancel** of a
        running task and stop the indicator at its own end (#1463).
    jobs : JobLog, optional
        The jobs of the session (#1926). A task started with a ``label`` is added to it as
        a job and ended there when its outcome is applied or it is abandoned. The default
        is ``None``, no log. Several services may share one log.
    """

    def __init__(self, *, poll_ms: int, indicator: Any = None, jobs: JobLog | None = None) -> None:
        self._poll_ms = poll_ms
        self._indicator = indicator
        self._jobs = jobs
        self._job: Job | None = None
        self._runner = TaskRunner()
        self._timer: Any = None
        self._on_finished: Callable[[TaskOutcome], None] | None = None
        self._shown = False

    @property
    def busy(self) -> bool:
        """Whether a task is active: started, and its outcome not yet applied."""
        return self._runner.busy

    @property
    def active(self) -> BackgroundTask | None:
        """The active task, else ``None``."""
        return self._runner.active

    @property
    def future(self) -> Future[Any] | None:
        """The future of the active task, else ``None``."""
        task = self._runner.active
        return None if task is None else task.future

    @property
    def polling(self) -> bool:
        """Whether the main-thread poll timer runs."""
        return self._timer is not None

    def start(
        self,
        fn: Callable[..., Any],
        /,
        *args: Any,
        context: Any = None,
        label: str | None = None,
        on_finished: Callable[[TaskOutcome], None],
        cancellable: bool = False,
        reports_progress: bool = False,
        cancel: Callable[[], object] | None = None,
        go_to: Any = None,
    ) -> BackgroundTask | None:
        """Start ``fn(*args)`` on the worker thread, with the wait cursor and the indicator.

        The indicator starts before the work reaches the worker, so the platform setting it
        reads is read before this task opens any project file.

        Parameters
        ----------
        fn : callable
            The work. It runs on the worker thread and must not touch a Qt object.
        *args : object
            The positional arguments of ``fn``.
        context : object, optional
            A value that identifies the task, returned on its outcome.
        label : str, optional
            The name that the busy indicator shows, and the name of the task's job in the
            **Jobs** panel. The default is ``None``, which leaves the indicator as it is and
            makes no job.
        on_finished : callable
            Called on the main thread with the [`TaskOutcome`][tether.gui.tasks.TaskOutcome]
            when the task finishes. The service is not busy when it is called.
        cancellable : bool, optional
            Whether the task can be cancelled; the indicator then offers **Cancel**. The
            default is ``False``.
        reports_progress : bool, optional
            Whether the task reports its progress (see
            [`ProgressReport`][tether.gui.tasks.ProgressReport]). The default is ``False``.
        cancel : callable, optional
            What **Cancel** calls for a cancellable task, in the indicator and in the
            **Jobs** panel alike: the caller's own cancel, such as one that also forgets
            the task. The default is ``None``, the service's
            [`cancel`][tether.gui.task_service.TaskService.cancel].
        go_to : object, optional
            What the **Jobs** panel's **Go to result** opens once the task is done: a
            section id, or a callable that opens a file. The default is ``None``.

        Returns
        -------
        BackgroundTask or None
            The new task, or ``None`` when a task is already active.
        """
        from pyqtgraph.Qt import QtCore, QtWidgets

        if self._runner.busy:
            return None
        # The indicator starts before the work is submitted (#1785). Its start reads the
        # reduced-motion setting, which forks gsettings on Linux. A child forked while the
        # worker has a project open holds that file's HDF5 lock until it closes its copy of
        # the descriptor, and the worker's next open of the file can be refused meanwhile.
        shown = label is not None and self._indicator is not None
        if shown:
            self._indicator.start(label)
        ended = collect_on_main_thread()
        try:
            task = self._runner.submit(
                fn,
                *args,
                context=context,
                cancellable=cancellable,
                reports_progress=reports_progress,
            )
        except BaseException:
            ended()
            raise
        if task is None:  # pragma: no cover - the busy check above refuses first
            ended()
            if shown:
                self._indicator.stop()
            return None
        # Also for a task that is abandoned: its work runs on.
        task.future.add_done_callback(lambda _future: ended())
        self._on_finished = on_finished
        self._shown = shown
        cancel_action = (cancel or self.cancel) if cancellable else None
        if self._shown:
            offer_cancel = getattr(self._indicator, "offer_cancel", None)
            if cancel_action is not None and offer_cancel is not None:
                offer_cancel(cancel_action)
        if self._jobs is not None and label is not None:
            self._job = self._jobs.begin(label, task, cancel=cancel_action, go_to=go_to)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        self._timer = QtCore.QTimer()
        self._timer.setInterval(self._poll_ms)
        self._timer.timeout.connect(self.poll)
        self._timer.start()
        return task

    def poll(self) -> None:
        """Apply the outcome of the active task when it has finished.

        The poll timer calls this on the main thread. It does nothing while the task runs.
        """
        outcome = self._runner.take_finished()
        if outcome is None:
            self._show_progress()
            self._show_cancelling()
            return
        on_finished = self._on_finished
        job = self._job
        self._end()
        if self._jobs is None or job is None:
            if on_finished is not None:
                on_finished(outcome)
            return
        try:
            # The first status-bar line the outcome posts is the job's result line.
            with self._jobs.applying(job):
                if on_finished is not None:
                    on_finished(outcome)
        finally:
            self._jobs.end(job, outcome)

    def cancel(self) -> bool:
        """Ask the active task to stop; the stop is a request the work answers.

        The outcome arrives on the poll after the work returns. It is ``CANCELLED`` when the
        work stops on its token, and ``DONE`` or ``FAILED`` as usual when it finishes anyway.

        Returns
        -------
        bool
            ``True`` when the active task is cancellable and not yet finished, else ``False``.
        """
        task = self._runner.active
        return task is not None and task.cancel()

    def _show_progress(self) -> None:
        task = self._runner.active
        set_progress = getattr(self._indicator, "set_progress", None)
        if self._shown and task is not None and set_progress is not None:
            fraction = task.progress
            if fraction is not None:
                set_progress(fraction)

    def _show_cancelling(self) -> None:
        # The cancel can come from the Jobs panel or a page, which the indicator does not see.
        task = self._runner.active
        show_cancelling = getattr(self._indicator, "show_cancelling", None)
        if self._shown and task is not None and task.cancel_requested and show_cancelling:
            show_cancelling()

    def abandon(self) -> BackgroundTask | None:
        """Forget the active task without waiting for it, and restore the cursor.

        The outcome of the task is not applied. The work keeps running on the worker thread
        until it stops; the returned task's future settles then.

        Returns
        -------
        BackgroundTask or None
            The task that was active, else ``None``.
        """
        task = self._runner.abandon()
        if task is not None:
            job = self._job
            self._end()
            if self._jobs is not None and job is not None:
                self._jobs.forget(job)
        return task

    def shutdown(self) -> None:
        """Stop the worker thread after its work, without waiting for it."""
        self._runner.shutdown()

    def _end(self) -> None:
        # Undo exactly what start() did: one override cursor push, one indicator start.
        from pyqtgraph.Qt import QtWidgets

        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        self._on_finished = None
        self._job = None
        self._shown = False
        if self._indicator is not None:
            self._indicator.stop()
        QtWidgets.QApplication.restoreOverrideCursor()
