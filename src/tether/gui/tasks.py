# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The background tasks of the window: a core that imports no Qt module (#343).

A long action of the window, such as the whole-project fit, runs on one worker thread so the
window stays live. This module holds the state of that work. The Qt adapter
[`TaskService`][tether.gui.task_service.TaskService] polls it from a main-thread timer and
applies each result on the main thread.

* A [`TaskRunner`][] runs **one task at a time** on one worker thread
  (``ThreadPoolExecutor(max_workers=1)``). A second submit while a task is active is refused.
* A [`BackgroundTask`][] reports its [`TaskState`][]. The state is read from the task's
  ``Future`` each time, so the core stores no second copy of it.
* Cancellation is part of the core. A task submitted as cancellable gets a [`CancelToken`][];
  its work stops by raising [`TaskCancelled`][]. A task that is not cancellable refuses a
  cancel; the whole-project fit is cancellable (#625).
* Progress is optional. A task submitted with ``reports_progress`` gets a [`ProgressReport`][]
  and tells it how far it is; the window reads the fraction and shows it (#627).
* A [`JobLog`][] keeps the named tasks of the session, running and finished, for the **Jobs**
  panel (#1926): what each is, how far it is, its elapsed time, its **Cancel** and its result
  line. The log only reads a task; it starts, stops and changes none.

The state names are those of the stored jobs of the job coordinator (#895). This module stores
nothing in a project and keeps no record that outlives the process. A stored job can therefore
back a task later with no change for the callers of [`TaskRunner`][].
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from concurrent.futures import Future

__all__ = [
    "BackgroundTask",
    "CancelToken",
    "Job",
    "JobLog",
    "ProgressReport",
    "TaskCancelled",
    "TaskOutcome",
    "TaskRunner",
    "TaskState",
]


class TaskState(StrEnum):
    """The state of a background task.

    The values are those of the job states of the job coordinator (#895), so one name means
    one state in both places.
    """

    #: Submitted and not started.
    QUEUED = "queued"
    #: The worker thread runs the task now.
    RUNNING = "running"
    #: The task returned a value.
    DONE = "done"
    #: The task raised an error.
    FAILED = "failed"
    #: The task stopped on a cancel, or a cancel removed it before it started.
    CANCELLED = "cancelled"
    #: A stored job whose owner stopped. An in-process task never reads as this state.
    INTERRUPTED = "interrupted"


class TaskCancelled(Exception):  # noqa: N818 - a signal, not an error
    """Raised by the work of a cancellable task to stop it as cancelled."""


class CancelToken:
    """A thread-safe flag that asks a running task to stop.

    The work of a cancellable task receives the token as its ``cancel`` keyword argument and
    reads it between its steps.
    """

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        """Ask the task to stop."""
        self._event.set()

    @property
    def cancelled(self) -> bool:
        """Whether a cancel was asked for."""
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        """Raise [`TaskCancelled`][] when a cancel was asked for.

        Raises
        ------
        TaskCancelled
            When [`cancel`][tether.gui.tasks.CancelToken.cancel] was called.
        """
        if self._event.is_set():
            raise TaskCancelled


class ProgressReport:
    """How far a task is, written by its work and read by the window.

    The work of a task submitted with ``reports_progress`` receives the report as its
    ``progress`` keyword argument. The fraction is one attribute that the work replaces, so
    the main thread reads either the old or the new value and needs no lock.

    Examples
    --------
    >>> from tether.gui.tasks import ProgressReport
    >>> report = ProgressReport()
    >>> report.fraction is None
    True
    >>> report.report(3, 4)
    >>> report.fraction
    0.75
    >>> report.count
    (3, 4)
    """

    def __init__(self) -> None:
        self._fraction: float | None = None
        self._count: tuple[float, float] | None = None

    @property
    def fraction(self) -> float | None:
        """The part done, from 0 to 1, or ``None`` before the first report."""
        return self._fraction

    @property
    def count(self) -> tuple[float, float] | None:
        """The last ``(done, total)`` reported, or ``None`` before the first report (#1926)."""
        return self._count

    def report(self, done: float, total: float) -> None:
        """Record that ``done`` of ``total`` steps are done; a ``total`` of 0 or less is ignored."""
        if total > 0:
            # One tuple, replaced whole, so the main thread never reads a done of one report
            # with the total of another.
            self._count = (done, total)
            self._fraction = min(1.0, max(0.0, done / total))


@dataclass(frozen=True)
class TaskOutcome:
    """The end of one task, as [`TaskRunner.take_finished`][] returns it.

    Attributes
    ----------
    context : object
        The value given as ``context`` at submit, for example the key of the molecule.
    state : TaskState
        [`TaskState.DONE`][], [`TaskState.FAILED`][] or [`TaskState.CANCELLED`][].
    value : object
        The return value of a task that is done, else ``None``.
    error : BaseException or None
        The error of a task that failed, else ``None``.
    """

    context: Any
    state: TaskState
    value: Any = None
    error: BaseException | None = None


class BackgroundTask:
    """One task that a [`TaskRunner`][] submitted.

    Parameters
    ----------
    future : concurrent.futures.Future
        The future of the work on the worker thread.
    context : object
        A value that the caller uses to identify the task.
    token : CancelToken or None
        The cancel token of a cancellable task, else ``None``.
    progress : ProgressReport or None, optional
        The progress report of a task that reports progress. The default is ``None``.
    """

    def __init__(
        self,
        future: Future[Any],
        context: Any,
        token: CancelToken | None,
        progress: ProgressReport | None = None,
    ) -> None:
        self._future = future
        self._context = context
        self._token = token
        self._progress = progress

    @property
    def future(self) -> Future[Any]:
        """The future of the work. It settles when the work stops on the worker thread."""
        return self._future

    @property
    def context(self) -> Any:
        """The value given as ``context`` at submit."""
        return self._context

    @property
    def cancellable(self) -> bool:
        """Whether [`cancel`][tether.gui.tasks.BackgroundTask.cancel] can stop the task."""
        return self._token is not None

    @property
    def progress(self) -> float | None:
        """The part done, from 0 to 1, or ``None`` when the task has reported none."""
        return None if self._progress is None else self._progress.fraction

    @property
    def progress_count(self) -> tuple[float, float] | None:
        """The last ``(done, total)`` the task reported, or ``None`` (#1926)."""
        return None if self._progress is None else self._progress.count

    @property
    def cancel_requested(self) -> bool:
        """Whether a cancel was asked for and accepted."""
        return self._token is not None and self._token.cancelled

    @property
    def done(self) -> bool:
        """Whether the work stopped, for any reason."""
        return self._future.done()

    @property
    def state(self) -> TaskState:
        """The state of the task, read from its future now."""
        future = self._future
        if future.cancelled():
            return TaskState.CANCELLED
        if not future.done():
            return TaskState.RUNNING if future.running() else TaskState.QUEUED
        error = future.exception()
        if error is None:
            return TaskState.DONE
        if isinstance(error, TaskCancelled):
            return TaskState.CANCELLED
        return TaskState.FAILED

    def cancel(self) -> bool:
        """Ask the task to stop.

        A task that has not started is removed from the queue. A running task stops when its
        work next reads its token.

        Returns
        -------
        bool
            ``True`` when the task is cancellable and not yet finished, else ``False``. A task
            that is not cancellable is left as it is.
        """
        if self._token is None or self._future.done():
            return False
        self._token.cancel()
        self._future.cancel()
        return True

    def outcome(self) -> TaskOutcome:
        """Return the outcome of the task.

        Returns
        -------
        TaskOutcome
            The state, the return value and the error of the finished task.

        Raises
        ------
        RuntimeError
            When the work has not stopped.
        """
        state = self.state
        if state is TaskState.DONE:
            return TaskOutcome(self._context, state, value=self._future.result())
        if state is TaskState.FAILED:
            return TaskOutcome(self._context, state, error=self._future.exception())
        if state is TaskState.CANCELLED:
            return TaskOutcome(self._context, state)
        raise RuntimeError(f"the task is {state.value}, not finished")


class TaskRunner:
    """Run one background task at a time on one worker thread.

    The runner holds the active task until a caller takes its outcome with
    [`take_finished`][tether.gui.tasks.TaskRunner.take_finished] or forgets it with
    [`abandon`][tether.gui.tasks.TaskRunner.abandon]. Both are called from one thread, the
    thread that submits.

    Examples
    --------
    >>> from tether.gui.tasks import TaskRunner, TaskState
    >>> runner = TaskRunner()
    >>> task = runner.submit(lambda x: x * 2, 21, context="m0")
    >>> _ = task.future.result(timeout=5)
    >>> outcome = runner.take_finished()
    >>> (outcome.context, outcome.state is TaskState.DONE, outcome.value, runner.busy)
    ('m0', True, 42, False)
    >>> runner.shutdown()
    """

    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._active: BackgroundTask | None = None

    @property
    def active(self) -> BackgroundTask | None:
        """The task that was submitted and not yet taken or abandoned, else ``None``."""
        return self._active

    @property
    def busy(self) -> bool:
        """Whether a task is active. An active task can be finished and not yet taken."""
        return self._active is not None

    def submit(
        self,
        fn: Callable[..., Any],
        /,
        *args: Any,
        context: Any = None,
        cancellable: bool = False,
        reports_progress: bool = False,
    ) -> BackgroundTask | None:
        """Start ``fn(*args)`` on the worker thread.

        Parameters
        ----------
        fn : callable
            The work. A cancellable task is called as ``fn(*args, cancel=token)``.
        *args : object
            The positional arguments of ``fn``.
        context : object, optional
            A value that identifies the task, returned on its outcome. The default is
            ``None``.
        cancellable : bool, optional
            Whether the task gets a [`CancelToken`][]. The default is ``False``.
        reports_progress : bool, optional
            Whether the task gets a [`ProgressReport`][], as ``fn(*args, progress=report)``.
            The default is ``False``.

        Returns
        -------
        BackgroundTask or None
            The new active task, or ``None`` when a task is already active.
        """
        if self._active is not None:
            return None
        token = CancelToken() if cancellable else None
        report = ProgressReport() if reports_progress else None
        keywords: dict[str, Any] = {}
        if token is not None:
            keywords["cancel"] = token
        if report is not None:
            keywords["progress"] = report
        call = partial(fn, *args, **keywords)
        self._active = BackgroundTask(self._executor.submit(call), context, token, report)
        return self._active

    def take_finished(self) -> TaskOutcome | None:
        """Return the outcome of the active task when it has finished, and clear it.

        Returns
        -------
        TaskOutcome or None
            The outcome, or ``None`` when no task is active or the active task still runs.
            The runner is not busy after an outcome is returned.
        """
        task = self._active
        if task is None or not task.done:
            return None
        self._active = None
        return task.outcome()

    def abandon(self) -> BackgroundTask | None:
        """Forget the active task without waiting for it.

        The work is not stopped. Its future still settles when the work stops, so a caller
        that must wait for the work, such as a lock release, keeps the returned task.

        Returns
        -------
        BackgroundTask or None
            The task that was active, else ``None``.
        """
        task, self._active = self._active, None
        return task

    def shutdown(self) -> None:
        """Stop the worker thread after its work, without waiting for it."""
        self._executor.shutdown(wait=False)


def _number(value: float) -> str:
    """``12`` for a whole number, ``2.5`` for any other."""
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


@dataclass(eq=False)
class Job:
    """One named task of the session, as the **Jobs** panel lists it (#1926).

    A [`JobLog`][] makes it when the task starts and ends it when the window applies the
    task's outcome or forgets the task. The job only reads its task: its
    [`cancel`][tether.gui.tasks.Job.cancel] calls the same action as the **Cancel** that the
    window offers for that task, and nothing else.

    Attributes
    ----------
    number : int
        The job's place in the session, from 1.
    name : str
        What the job is, as the busy indicator names it.
    task : BackgroundTask or None
        The task the job reads its progress from while it runs. The log lets it go when the
        job ends, keeping only the last progress text, so a finished job never holds the
        task's result, such as a preview's movie frames (#1415).
    started : float
        The time it started, in seconds of the log's clock.
    cancel_action : callable or None
        What **Cancel** calls, the window's own cancel of the task; ``None`` for a task
        that cannot be cancelled, and once the job has ended.
    go_to : object
        What **Go to result** opens once the job is done: a section id, or a callable that
        opens a file. ``None`` offers no **Go to result**.
    ended : float or None
        The time it ended, or ``None`` while it runs.
    state : TaskState or None
        How it ended, or ``None`` while it runs.
    result_line : str
        The line that says how it ended: the first status-bar line the window posted while
        it applied the outcome, else a line made from the state.
    posted : bool
        Whether the window posted ``result_line`` itself.
    announced : bool
        Whether the job ended with an outcome the window applied, as against a task the
        window forgot. Only such an end raises the mark of the **Jobs** indicator.
    final_progress : str
        The progress text the job showed when it ended.
    cancellable : bool
        Whether the job started with a **Cancel**; it keeps that after the job ends.
    project : str or os.PathLike or None
        The project that was open when the job started, or ``None`` (#2063). A section that
        **Go to result** opens is a section of that project, so the result is offered only
        while that project is open; see [`result_elsewhere`][tether.gui.tasks.Job.result_elsewhere].
    identity : callable or None
        Returns the identity of the file at a path, the same for every hard link to it, or
        ``None`` when it has none (#2084). ``None`` compares two projects by their paths.
    """

    number: int
    name: str
    task: BackgroundTask | None
    started: float
    cancel_action: Callable[[], object] | None = field(default=None, repr=False)
    go_to: Any = field(default=None, repr=False)
    ended: float | None = None
    state: TaskState | None = None
    result_line: str = ""
    posted: bool = False
    announced: bool = False
    final_progress: str = field(default="", repr=False)
    project: str | os.PathLike[str] | None = None
    identity: Callable[[str | os.PathLike[str]], object | None] | None = field(
        default=None, repr=False
    )
    cancellable: bool = field(init=False, default=False)

    def __post_init__(self) -> None:
        """Note whether the job starts with a **Cancel**."""
        self.cancellable = self.cancel_action is not None

    @property
    def running(self) -> bool:
        """Whether the job has not ended."""
        return self.ended is None

    def elapsed(self, now: float) -> float:
        """Return the seconds from its start to its end, or to ``now`` while it runs."""
        end = now if self.ended is None else self.ended
        return max(0.0, end - self.started)

    def progress_text(self) -> str:
        """How far the job is: ``12 of 32``, ``40 %``, or ``""`` when the task reports none.

        A job that has ended gives the last value it showed.
        """
        if self.task is None:
            return self.final_progress
        count = self.task.progress_count
        if count is not None:
            done, total = count
            return f"{_number(done)} of {_number(total)}"
        fraction = self.task.progress
        return "" if fraction is None else f"{round(100 * fraction)} %"

    @property
    def can_cancel(self) -> bool:
        """Whether **Cancel** can act: the job runs, is cancellable, and was not cancelled."""
        return (
            self.running
            and self.task is not None
            and self.cancel_action is not None
            and not self.task.cancel_requested
        )

    def cancel(self) -> bool:
        """Call the window's cancel of the task; return whether a cancel was asked for.

        Returns
        -------
        bool
            ``False`` when [`can_cancel`][tether.gui.tasks.Job.can_cancel] is false, and
            then nothing is called.
        """
        if not self.can_cancel or self.cancel_action is None:
            return False
        self.cancel_action()
        return True

    @property
    def result_target(self) -> Any:
        """What **Go to result** opens: ``go_to`` once the job is done, else ``None``."""
        return self.go_to if self.state is TaskState.DONE else None

    def result_elsewhere(self, open_project: str | os.PathLike[str] | None) -> str | None:
        """Name the project of the result when it is not ``open_project``, else ``None`` (#2063).

        A section that **Go to result** opens shows the project open now, so a section result
        of another project is not offered: this returns the file name of the job's project
        while another project, or none, is open. With an ``identity``, a hard link to the job's
        project is the same project (#2084). A result that a callable opens, such as the
        project an extraction wrote, opens its own file and is offered whatever is open, as
        is a result of a job that started with no project open.

        Examples
        --------
        >>> from tether.gui.tasks import Job, TaskState
        >>> job = Job(1, "Idealizing project", None, 0.0, go_to="curate", project="a.tether")
        >>> job.state = TaskState.DONE
        >>> job.result_elsewhere("a.tether"), job.result_elsewhere("b.tether")
        (None, 'a.tether')
        """
        target = self.result_target
        if target is None or callable(target) or self.project is None:
            return None
        if open_project is not None and _same_file(self.project, open_project, self.identity):
            return None
        return os.path.basename(os.fspath(self.project))


def _same_file(
    a: str | os.PathLike[str],
    b: str | os.PathLike[str],
    identity: Callable[[str | os.PathLike[str]], object | None] | None = None,
) -> bool:
    """Whether two paths name one file: by ``identity`` when it knows both files, else by path.

    The paths are compared after symbolic links and case where the system folds it.
    """
    if identity is not None:
        first, second = identity(a), identity(b)
        if first is not None and second is not None:
            return first == second
    return os.path.normcase(os.path.realpath(os.fspath(a))) == os.path.normcase(
        os.path.realpath(os.fspath(b))
    )


_END_WORDS = {
    TaskState.DONE: "finished",
    TaskState.FAILED: "failed",
    TaskState.CANCELLED: "cancelled",
    TaskState.INTERRUPTED: "stopped; its result is not shown",
}


class JobLog:
    """The named tasks of one session, running and finished, oldest first (#1926).

    The task service ([`TaskService`][tether.gui.task_service.TaskService]) adds a job when
    it starts a task that has a name and ends it when the task's outcome is applied or the
    task is forgotten. The **Jobs** indicator and panel read the log. Nothing here starts,
    stops or changes a task, and the log keeps nothing after the process ends.

    Parameters
    ----------
    clock : callable, optional
        The clock of the elapsed times, in seconds. The default is ``time.monotonic``.
    project : callable, optional
        Returns the project open now, or ``None``. Each job records it when it begins
        (#2063). The default is ``None``: no job records a project.
    identity : callable, optional
        Returns the identity of the file at a path, or ``None`` when it has none. Each job
        compares its project with the open one by it, so that a hard link to a project is that
        project (#2084). The window gives [`file_identity`][tether.project.lock.file_identity]
        (ADR-0112). The default is ``None``: the paths are compared.

    Examples
    --------
    >>> from tether.gui.tasks import JobLog, TaskRunner, TaskState
    >>> runner, log = TaskRunner(), JobLog()
    >>> task = runner.submit(lambda: 42)
    >>> job = log.begin("Answer", task)
    >>> _ = task.future.result(timeout=5)
    >>> log.end(job, runner.take_finished())
    >>> (job.state is TaskState.DONE, job.result_line, log.unseen)
    (True, 'Answer: finished', 1)
    >>> runner.shutdown()
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        project: Callable[[], str | os.PathLike[str] | None] | None = None,
        identity: Callable[[str | os.PathLike[str]], object | None] | None = None,
    ) -> None:
        self._clock = clock
        self._project = project
        self._identity = identity
        self._jobs: list[Job] = []
        self._listeners: list[Callable[[Job | None], object]] = []
        self._applying: Job | None = None
        self._unseen = 0

    @property
    def jobs(self) -> list[Job]:
        """Every job of the session, oldest first."""
        return list(self._jobs)

    @property
    def running(self) -> list[Job]:
        """The jobs that have not ended, oldest first."""
        return [job for job in self._jobs if job.running]

    @property
    def unseen(self) -> int:
        """How many jobs ended with an outcome since the user last saw the finished ones."""
        return self._unseen

    def now(self) -> float:
        """Return the time of the log's clock."""
        return self._clock()

    def open_project(self) -> str | os.PathLike[str] | None:
        """Return the project open now, or ``None`` when none is or the log reads none."""
        return None if self._project is None else self._project()

    def subscribe(self, listener: Callable[[Job | None], object]) -> None:
        """Call ``listener(job)`` when a job begins or ends, and ``listener(None)`` when seen."""
        self._listeners.append(listener)

    def mark_seen(self) -> None:
        """Note that the user has seen the finished jobs: the indicator drops its mark."""
        if self._unseen:
            self._unseen = 0
            self._notify(None)

    def begin(
        self,
        name: str,
        task: BackgroundTask,
        *,
        cancel: Callable[[], object] | None = None,
        go_to: Any = None,
    ) -> Job:
        """Add a running job for ``task`` and return it.

        Parameters
        ----------
        name : str
            What the job is.
        task : BackgroundTask
            The task, read for its state and progress.
        cancel : callable, optional
            The window's own cancel of the task. The default is ``None``: no **Cancel**.
        go_to : object, optional
            What **Go to result** opens once the job is done: a section id or a callable.
            The default is ``None``. The job records the project open now with it (#2063).
        """
        job = Job(
            len(self._jobs) + 1,
            name,
            task,
            self._clock(),
            cancel,
            go_to,
            project=self.open_project(),
            identity=self._identity,
        )
        self._jobs.append(job)
        self._notify(job)
        return job

    @contextmanager
    def applying(self, job: Job | None) -> Iterator[None]:
        """Make the first line given to `note_line` inside the block ``job``'s result line."""
        previous, self._applying = self._applying, job
        try:
            yield
        finally:
            self._applying = previous

    def note_line(self, text: str) -> None:
        """Take ``text``, a status-bar line, as the result line of the job being applied."""
        job = self._applying
        if job is not None and not job.posted:
            job.result_line = text
            job.posted = True

    def end(self, job: Job, outcome: TaskOutcome) -> None:
        """End ``job`` with the outcome the window applied; the indicator raises its mark."""
        if not job.running:
            return
        job.announced = True
        self._unseen += 1
        self._close(job, outcome.state, outcome.error)

    def forget(self, job: Job) -> None:
        """End ``job`` whose task the window forgot: cancelled, or stopped with no result."""
        if not job.running:
            return
        cancelled = job.task is not None and job.task.cancel_requested
        self._close(job, TaskState.CANCELLED if cancelled else TaskState.INTERRUPTED, None)

    def _close(self, job: Job, state: TaskState, error: BaseException | None) -> None:
        job.ended = self._clock()
        job.state = state
        # Keep what the panel shows and let the task go: its future holds the result.
        job.final_progress = job.progress_text()
        job.task = None
        job.cancel_action = None
        if not job.posted:
            words = _END_WORDS.get(state, state.value)
            job.result_line = (
                f"{job.name} failed: {error}" if error is not None else f"{job.name}: {words}"
            )
        self._notify(job)

    def _notify(self, job: Job | None) -> None:
        for listener in list(self._listeners):
            listener(job)
