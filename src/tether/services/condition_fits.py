# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``idealize --each-condition`` service command: one fit for each condition (#2222).

[`read_plan`][] says what a run would fit: for each condition its readable label, its
molecules, its movies and the name of its model. [`run`][] then makes one fit for each
condition, one after another under one project lock, with the fit of
[`tether.services.idealize`][]. Each model is saved as soon as its fit is done, so a failure or
a cancel keeps the models saved before it. The result gives each condition its state.

A model takes the readable label of its condition and the method as its name, for example
``WT_vbconhmm``, and records the condition (ADR-0024). A run never replaces a model that does
not record the same condition and method. The core is imported when the command runs (ADR-0100).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services import idealize as _idealize
from tether.services.base import CommandFailed, Request, RequestRefused
from tether.services.idealize import FitScope, IdealizeRequest, SidecarUnavailable

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from typing import Protocol

    from tether.project.core import Project
    from tether.project.idealize import ModelOrigin

    class Cancel(Protocol):
        """A flag that asks the run to stop: the ``CancelToken`` of a job or of the window."""

        @property
        def cancelled(self) -> bool:
            """Whether a cancel was asked for."""


__all__ = [
    "CANCELLED",
    "FAILED",
    "KEEP_BOTH",
    "NOT_STARTED",
    "REPLACE",
    "SAVED",
    "SKIPPED",
    "ConditionFit",
    "ConditionFitsRequest",
    "ConditionFitsResult",
    "ConditionPlan",
    "FitPlan",
    "FitStep",
    "read_plan",
    "run",
    "run_held",
]

#: The states of a condition in a result.
SAVED, FAILED, CANCELLED, SKIPPED, NOT_STARTED = (
    "saved",
    "failed",
    "cancelled",
    "skipped",
    "not started",
)

#: What to do when a model has the name of a new one: number the new one, or replace it.
KEEP_BOTH, REPLACE = "keep_both", "replace"

_NO_MOLECULE = "it has no molecule to fit"


@dataclasses.dataclass(frozen=True, kw_only=True)
class ConditionFitsRequest(Request):
    """Fit each condition of a project separately, each as a model of its own.

    ``conditions`` holds the conditions to fit, each by its id or by its label (empty = every
    condition). ``model_names`` gives one name for each of ``conditions``, in the same order; an
    empty text, or no names, takes the label and the method. ``on_existing`` says what to do
    when a model has the name already: ``keep_both`` gives the new model the next free number,
    ``replace`` replaces a model that records the same condition and method, and the empty text
    refuses the run. The other fields are those of
    [`IdealizeRequest`][tether.services.idealize.IdealizeRequest], for every fit.
    """

    COMMAND: ClassVar[str] = "idealize --each-condition"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "sidecar_python")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    conditions: tuple[str, ...] = ()
    model_names: tuple[str, ...] = ()
    on_existing: str = ""
    method: str | None = None
    nstates: int | None = None
    nstates_grid: str | None = None
    include_rejected: bool = False
    seed: int | None = None
    max_restarts: int | None = None
    sidecar_timeout: float | None = None
    sidecar_python: str | None = None


@dataclasses.dataclass(frozen=True)
class ConditionPlan:
    """What a run would fit for one condition.

    ``molecule_ids`` are the molecules that the fit takes now. ``n_undecided`` counts the
    undecided molecules without the ones that a finished curation leaves out, which are
    ``n_left_out``. ``n_movies`` and ``frame_times`` are those of ``molecule_ids``; the frame
    times are the different ones, in seconds, with ``None`` for a movie that has none.
    """

    condition_id: str
    label: str
    molecule_ids: tuple[str, ...]
    n_rejected: int
    n_undecided: int
    n_left_out: int
    n_movies: int
    frame_times: tuple[float | None, ...]
    #: The name of the new model, with its number when the run keeps both.
    model_name: str
    #: The stored model that has the name asked for, and its origin, or ``None``.
    existing: tuple[str, ModelOrigin] | None = None
    #: Why the stored model cannot be replaced, or ``""`` when it can or when there is none.
    replace_refusal: str = ""

    @property
    def skipped(self) -> str:
        """Why the run skips this condition, or ``""``."""
        return "" if self.molecule_ids else _NO_MOLECULE

    @property
    def warning(self) -> str:
        """The warning about its frame times, or ``""``. The fit is not refused."""
        if len(self.frame_times) < 2:
            return ""
        times = ", ".join("unknown" if t is None else f"{t:g} s" for t in self.frame_times)
        return (
            f"the movies of {self.label} have different frame times ({times}), and one model "
            "gives them the same transition probabilities per frame"
        )


@dataclasses.dataclass(frozen=True)
class FitPlan:
    """What a run would fit: the chosen conditions, in the order of the fits."""

    method: str
    conditions: tuple[ConditionPlan, ...]
    #: How many molecules of the project have no condition. No condition fit takes them.
    n_no_condition: int

    @property
    def fits(self) -> tuple[ConditionPlan, ...]:
        """The conditions that have a molecule to fit."""
        return tuple(c for c in self.conditions if not c.skipped)

    @property
    def warnings(self) -> tuple[str, ...]:
        """The warnings of the conditions that are fitted."""
        return tuple(c.warning for c in self.fits if c.warning)


@dataclasses.dataclass(frozen=True)
class FitStep:
    """How far a run is: ``condition`` 2 of ``conditions`` 3, ``fit`` 3 of ``fits`` 4.

    Both count from 1. ``fits`` is the number of state counts that are tried, and ``saving``
    is true when they are done and the model is being saved.
    """

    condition: int
    conditions: int
    label: str
    fit: int
    fits: int
    saving: bool = False


@dataclasses.dataclass(frozen=True)
class ConditionFit:
    """The outcome of one condition. ``nstates`` and ``n_molecules`` are those of its model."""

    condition_id: str
    label: str
    model_name: str
    state: str
    reason: str = ""
    n_molecules: int = 0
    nstates: int | None = None


@dataclasses.dataclass(frozen=True)
class ConditionFitsResult:
    """The outcome of a run, one [`ConditionFit`][] for each condition of the plan."""

    project: Path
    method: str
    conditions: tuple[ConditionFit, ...]
    n_no_condition: int = 0
    warnings: tuple[str, ...] = ()
    #: Why the run ended before its last condition, or ``""``.
    stopped: str = ""

    def in_state(self, *states: str) -> tuple[ConditionFit, ...]:
        """Return the conditions in one of ``states``."""
        return tuple(c for c in self.conditions if c.state in states)

    @property
    def unsaved(self) -> tuple[ConditionFit, ...]:
        """The conditions with a molecule to fit and no saved model: those to run again."""
        return self.in_state(FAILED, CANCELLED, NOT_STARTED)

    def problem(self) -> str:
        """Return which conditions were not saved, or ``""`` when each one was."""
        if not self.unsaved:
            return ""
        total = len(self.conditions) - len(self.in_state(SKIPPED))
        names = ", ".join(f"{c.label} ({c.state})" for c in self.unsaved)
        why = f"; {self.stopped}" if self.stopped else ""
        return f"{len(self.unsaved)} of {total} conditions were not saved: {names}{why}"


class _Cancelled(Exception):  # noqa: N818 - a signal, not an error
    """The cancel flag was set."""


# --- the plan -----------------------------------------------------------------------------------


def _for_condition(request: ConditionFitsRequest, plan: ConditionPlan | None) -> IdealizeRequest:
    """Return the request of the fit of one condition; with no plan, only to check the options."""
    return IdealizeRequest(
        project=request.project,
        method=request.method,
        nstates=request.nstates,
        nstates_grid=request.nstates_grid,
        model_name=None if plan is None else plan.model_name,
        conditions=() if plan is None else (plan.condition_id,),
        include_rejected=request.include_rejected,
        # Only a model that the plan found, and checked, is replaced.
        overwrite=plan is not None
        and plan.existing is not None
        and plan.existing[0] == plan.model_name,
        seed=request.seed,
        max_restarts=request.max_restarts,
        sidecar_timeout=request.sidecar_timeout,
        sidecar_python=request.sidecar_python,
    )


def _method_of(request: ConditionFitsRequest) -> str:
    """Refuse what needs no project; return the method."""
    if request.on_existing not in ("", KEEP_BOTH, REPLACE):
        raise RequestRefused(
            f"on_existing must be {KEEP_BOTH!r}, {REPLACE!r} or empty, got {request.on_existing!r}"
        )
    if request.model_names and len(request.model_names) != len(request.conditions):
        raise RequestRefused(
            f"{len(request.model_names)} model name(s) for {len(request.conditions)} named "
            "condition(s): give one name for each condition"
        )
    from tether.project import idealize as core

    for name in filter(None, request.model_names):
        _idealize._refuse_bad_model_name(name, core)
    return _idealize._plan(_for_condition(request, None)).method


def _chosen(request: ConditionFitsRequest, labels: Mapping[str, str]) -> list[str]:
    """Return the id of each condition that the request names, in its order."""
    if not request.conditions:
        return list(labels)
    chosen: list[str] = []
    for text in request.conditions:
        found = [text] if text in labels else [c for c, label in labels.items() if label == text]
        if not found:
            known = ", ".join(f"{label} ({c})" for c, label in labels.items()) or "none"
            raise RequestRefused(f"no condition {text!r} in the project (known: {known})")
        if len(found) > 1:
            raise RequestRefused(f"{text!r} names more than one condition: {', '.join(found)}")
        if found[0] in chosen:
            raise RequestRefused(f"the condition {text!r} is given twice")
        chosen += found
    return chosen


def _default_names(labels: Mapping[str, str], method: str) -> dict[str, str]:
    """Name the model of each condition of the project; no two get the same name."""
    from tether.project.scan import free_name, readable_name

    names: dict[str, str] = {}
    for condition_id, label in labels.items():
        names[condition_id] = free_name(f"{readable_name(label)}_{method}", names.values())
    return names


def _replace_refusal(origin: ModelOrigin, condition_id: str, method: str) -> str:
    """Why the fit of a condition cannot replace a stored model, or ``""``."""
    if origin.imported:
        return "it was imported from standalone tMAVEN"
    if origin.condition is None:
        return "it records no condition, so it can be a fit of the whole project"
    if origin.condition.condition_id != condition_id:
        return f"it is a fit of the condition {origin.condition.label}"
    if origin.model_type != method:
        return f"it is a fit with the method {origin.model_type}"
    return ""


def _frame_times(path: Path) -> dict[str, float | None]:
    """Return the frame time of each movie in seconds, or ``None`` when the project has none."""
    from tether.services.movie_import import read_frame_times_each

    return {
        t.movie_id: t.seconds if t.seconds > 0 else None for t in read_frame_times_each(path)[0]
    }


def read_plan(
    request: ConditionFitsRequest, project: Project, *, accepted_only: bool = False
) -> FitPlan:
    """Return what *request* would fit in *project* now (a read, for a preview).

    ``accepted_only`` is the rule of the application for the molecules, as in
    [`run_held`][]. A condition whose molecules are all left out is in the plan as skipped.
    A condition that no molecule is in is not in the plan, and is refused by name, as in
    [`fit_scope`][tether.services.idealize.fit_scope]: a corrected condition leaves such a row
    in ``/conditions``. Raises [`RequestRefused`][tether.services.base.RequestRefused] for an
    option or a condition that is not valid. It does not refuse a name:
    [`ConditionPlan.existing`][] and [`ConditionPlan.replace_refusal`][] say what a run would
    refuse.
    """
    from tether.project.conditions import condition_labels
    from tether.project.idealize import read_model_origins
    from tether.project.scan import free_name

    method = _method_of(request)
    labels = condition_labels(project.path)
    chosen = _chosen(request, labels)
    scopes = _idealize.fit_scopes(project, chosen)
    stored = read_model_origins(project)
    times = _frame_times(project.path)
    default = _default_names(labels, method)
    given = request.model_names or ("",) * len(chosen)
    asked = {c: name or default[c] for c, name in zip(chosen, given, strict=True)}
    taken = {*stored, *asked.values()}
    plans = []
    for condition_id, name in asked.items():
        scope = scopes[condition_id]
        ids = tuple(
            scope.taken(accepted_only=accepted_only, include_rejected=request.include_rejected)
        )
        movies = _movies(scope, ids)
        origin = stored.get(name)
        model_name = name
        if ids and origin is not None and request.on_existing == KEEP_BOTH:
            model_name = free_name(name, taken)
            taken.add(model_name)
        plans.append(
            ConditionPlan(
                condition_id=condition_id,
                label=labels[condition_id],
                molecule_ids=ids,
                n_rejected=len(scope.ids("rejected")),
                n_undecided=len(scope.ids("open", "kept")),
                n_left_out=len(scope.ids("left_out")),
                n_movies=len(movies),
                frame_times=_different(times.get(movie) for movie in movies),
                model_name=model_name,
                existing=None if origin is None else (name, origin),
                replace_refusal=(
                    "" if origin is None else _replace_refusal(origin, condition_id, method)
                ),
            )
        )
    everything = scopes[None]
    return FitPlan(
        method=method,
        conditions=tuple(plans),
        n_no_condition=sum(not row.condition_id for row in everything.rows),
    )


def _movies(scope: FitScope, ids: Sequence[str]) -> list[str]:
    wanted = set(ids)
    return list(dict.fromkeys(r.movie_id for r in scope.rows if r.molecule_id in wanted))


def _different(times: Iterable[float | None]) -> tuple[float | None, ...]:
    return tuple(sorted(set(times), key=lambda t: (t is None, t)))


def _runnable(request: ConditionFitsRequest, plan: FitPlan) -> FitPlan:
    """Refuse a plan that a run cannot follow, before its first fit."""
    if not plan.fits:
        names = ", ".join(c.label for c in plan.conditions) or "the project has no condition"
        raise RequestRefused(f"no condition has a molecule to fit: {names}")
    by_name: dict[str, str] = {}
    problems = []
    for c in plan.fits:
        name = c.model_name if c.existing is None else c.existing[0]  # the name asked for
        if name in by_name:
            raise RequestRefused(f"{by_name[name]} and {c.label} have the same model name {name!r}")
        by_name[name] = c.label
        if c.existing is None or request.on_existing == KEEP_BOTH:
            continue
        if request.on_existing != REPLACE:
            problems.append(f"the project already has the model {name!r}")
        elif c.replace_refusal:
            problems.append(f"the model {name!r} is not replaced: {c.replace_refusal}")
    if problems:
        way = "keep both models or give another name"
        if request.on_existing != REPLACE:
            way = "keep both models, replace the earlier fit or give another name"
        raise RequestRefused(f"{'; '.join(problems)} ({way})")
    return plan


# --- the run ------------------------------------------------------------------------------------


def run(request: ConditionFitsRequest) -> ConditionFitsResult:
    """Run *request* with the molecules that ``tether idealize`` takes.

    A condition that fails is in the result and raises nothing. Raises
    [`RequestRefused`][tether.services.base.RequestRefused] before the first fit for a request
    that is not valid, a name that cannot be used, or no molecule to fit;
    [`SidecarUnavailable`][tether.services.idealize.SidecarUnavailable] when the sidecar cannot
    start; and [`CommandFailed`][tether.services.base.CommandFailed] when the lock cannot be
    taken.
    """
    from tether.project.core import Project
    from tether.project.lock import LockError

    _method_of(request)
    try:
        project = Project.open(request.project)
        project.list_idealizations()
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {request.project}: {exc}") from exc
    _ready(request, project, accepted_only=False)
    try:
        project.acquire_lock()
    except (LockError, OSError) as exc:
        raise CommandFailed(f"cannot take the lock of {request.project}: {exc}") from exc
    try:
        return _fit_all(request, project, accepted_only=False)
    finally:
        project.release_lock()


def run_held(
    request: ConditionFitsRequest,
    project: Project,
    *,
    accepted_only: bool = False,
    cancel: Cancel | None = None,
    on_step: Callable[[FitStep], None] | None = None,
    _runner: Any = None,
) -> ConditionFitsResult:
    """Run *request* on a *project* handle that already holds the project's lock.

    For the application, as [`tether.services.idealize.run_held`][] is: ``accepted_only``
    takes only the accepted molecules and the undecided ones that a finished curation keeps.
    ``cancel`` stops the running fit before its model is saved. It raises nothing: the result
    names the condition as cancelled and the later ones as not started, and the saved models
    stay. ``on_step`` is called before each sidecar fit and before each save. The errors are
    those of [`run`][].
    """
    _ready(request, project, accepted_only=accepted_only)
    return _fit_all(request, project, accepted_only, cancel, on_step, _runner)


def _ready(request: ConditionFitsRequest, project: Project, *, accepted_only: bool) -> None:
    """Refuse what the request, the project or the sidecar refuses, before any write."""
    _runnable(request, read_plan(request, project, accepted_only=accepted_only))
    _idealize._require_sidecar(_idealize._plan(_for_condition(request, None)))


def _fit_all(
    request: ConditionFitsRequest,
    project: Project,
    accepted_only: bool,
    cancel: Cancel | None = None,
    on_step: Callable[[FitStep], None] | None = None,
    runner: Any = None,
) -> ConditionFitsResult:
    # Under the lock, so the names and the molecules are the ones of now.
    plan = _runnable(request, read_plan(request, project, accepted_only=accepted_only))
    done: dict[str, ConditionFit] = {}
    stopped = ""
    for number, c in enumerate(plan.fits, 1):
        if cancel is not None and cancel.cancelled:
            stopped = "the run was cancelled"
            break
        report = _Reporter(c.label, number, len(plan.fits), cancel, on_step)
        try:
            outcome = _fit_one(request, project, c, accepted_only, report, runner)
        except _Cancelled:
            stopped = "the run was cancelled"
            outcome = _outcome(c, CANCELLED, "it was cancelled before its model was saved")
        except Exception as exc:  # noqa: BLE001 - one condition must not lose the others
            outcome = _outcome(c, FAILED, str(exc) or type(exc).__name__)
            stopped = _why_stop(request, exc)
        done[c.condition_id] = outcome
        if stopped:
            break
    return ConditionFitsResult(
        project=project.path,
        method=plan.method,
        conditions=tuple(
            done.get(c.condition_id)
            or _outcome(c, SKIPPED if c.skipped else NOT_STARTED, c.skipped)
            for c in plan.conditions
        ),
        n_no_condition=plan.n_no_condition,
        warnings=plan.warnings,
        stopped=stopped,
    )


def _outcome(plan: ConditionPlan, state: str, reason: str = "") -> ConditionFit:
    return ConditionFit(plan.condition_id, plan.label, plan.model_name, state, reason)


class _Reporter:
    """Reports the steps of one condition, and raises [`_Cancelled`][] at each one."""

    def __init__(
        self,
        label: str,
        number: int,
        total: int,
        cancel: Cancel | None,
        on_step: Callable[[FitStep], None] | None,
    ) -> None:
        self._step = FitStep(number, total, label, 1, 1)
        self._told: FitStep | None = None
        self._cancel = cancel
        self._on_step = on_step

    def _tell(self, step: FitStep) -> None:
        if self._cancel is not None and self._cancel.cancelled:
            raise _Cancelled
        self._step = step
        if self._on_step is not None and step != self._told:
            self._told = step
            self._on_step(step)

    def fitting(self, done: int, total: int) -> None:
        # A restart of the sidecar fits again, so ``done`` can reach ``total``.
        self._tell(dataclasses.replace(self._step, fit=min(done + 1, total), fits=total))

    def saving(self) -> None:
        self._tell(dataclasses.replace(self._step, saving=True))


def _fit_one(
    request: ConditionFitsRequest,
    project: Project,
    c: ConditionPlan,
    accepted_only: bool,
    report: _Reporter,
    runner: Any,
) -> ConditionFit:
    one = _for_condition(request, c)
    fitted = _idealize._fit(
        one,
        _idealize._plan(one),
        project,
        [],
        accepted_only=accepted_only,
        # A guard also makes the save staged: the models saved before are in a whole file.
        write_guard=report.saving,
        on_fit=report.fitting,
        runner_fn=runner,
    ).fitted
    assert fitted is not None
    return dataclasses.replace(
        _outcome(c, SAVED), n_molecules=fitted.n_molecules, nstates=fitted.nstates
    )


def _why_stop(request: ConditionFitsRequest, error: Exception) -> str:
    """Why no later condition could be fitted after *error*, or ``""`` to go on."""
    from tether.idealize.driver import SidecarError
    from tether.project.lock import LockError

    cause = error.__cause__ if isinstance(error, CommandFailed) else error
    if isinstance(cause, LockError):
        return f"the lock of the project was lost: {cause}"
    if isinstance(cause, SidecarError):
        try:
            _idealize._require_sidecar(_idealize._plan(_for_condition(request, None)))
        except SidecarUnavailable as exc:
            return str(exc)
    return ""
