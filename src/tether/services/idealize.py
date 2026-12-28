# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``idealize`` service command: fit a whole project, or refit its stale models.

[`IdealizeRequest`][] holds what ``tether idealize`` takes on its command line, with the
same defaults; [`run`][] calls [`tether.project.idealize.idealize_molecules`][] once, or,
with ``stale_only``, [`tether.project.idealize.reidealize`][] for each model that has a
stale molecule (issue #657). The application's "Idealize project…" (#625) is the other
front end of the same command.

Before any project write the command checks that the sidecar can start (the startup
liveness probe of [`tether.idealize.supervisor.probe_sidecar`][]). When it cannot, the
command raises [`SidecarUnavailable`][] and writes nothing: no model and no lock file.
Otherwise it holds the project's single-writer lock for the whole fit, and each fit runs
under [`tether.idealize.supervisor.supervise_idealize`][], which restarts the sidecar on a
crash or a timeout.

The command stores the fit. It selects no active fit: that is the rule of #939, which the
command line reaches through #944. The core is imported when the command runs, not when
this module is imported (ADR-0100).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.idealize_choices import IDEALIZE_METHODS
from tether.services.base import CommandFailed, Request, RequestRefused, ServiceError

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Sequence

    import numpy as np

    from tether.idealize.supervisor import ProbeResult, SidecarSupervision
    from tether.project.core import Project
    from tether.project.idealize import FitCondition, StoredIdealization

__all__ = [
    "METHODS",
    "FitFacts",
    "FitRow",
    "FitScope",
    "IdealizeRequest",
    "IdealizeResult",
    "ModelFacts",
    "ModelRefit",
    "SidecarUnavailable",
    "StoredPath",
    "fit_scope",
    "fit_scopes",
    "parse_nstates_grid",
    "read_fit_facts",
    "run",
    "run_held",
    "sidecar_problem",
    "stored_path",
]

#: The whole-project methods, in the order a front end offers them (the default first).
METHODS: tuple[str, ...] = IDEALIZE_METHODS


class SidecarUnavailable(ServiceError):
    """The sidecar could not start, so nothing was fitted and nothing was written."""


@dataclasses.dataclass(frozen=True, kw_only=True)
class IdealizeRequest(Request):
    """Fit the molecules of one project, or refit the project's stale models.

    The fields are the options of ``tether idealize`` (``docs/cli.md``) with the same
    defaults. ``method=None`` is the library default
    ([`MODEL_TYPE_DEFAULT`][tether.project.idealize.MODEL_TYPE_DEFAULT]); ``nstates=None``
    selects the state count by maximum ELBO over ``nstates_grid``, a comma-separated list
    of state counts (``None`` is
    [`NSTATES_GRID_DEFAULT`][tether.project.idealize.NSTATES_GRID_DEFAULT]).
    ``conditions`` limits the fit to the molecules of those condition IDs (empty = every
    molecule), as one model; a model of one condition records it (#2222). ``None`` in a
    supervision field means the
    [`SidecarSupervision`][tether.idealize.supervisor.SidecarSupervision] default (§11.2).

    With ``stale_only`` the command refits each model that has a stale molecule, with the
    configuration the model stored, and the fit options must keep their defaults;
    ``model_name`` then limits the refit to that one model.
    """

    COMMAND: ClassVar[str] = "idealize"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "sidecar_python")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    method: str | None = None
    nstates: int | None = None
    nstates_grid: str | None = None
    model_name: str | None = None
    conditions: tuple[str, ...] = ()
    include_rejected: bool = False
    overwrite: bool = False
    seed: int | None = None
    stale_only: bool = False
    max_restarts: int | None = None
    sidecar_timeout: float | None = None
    sidecar_python: str | None = None


@dataclasses.dataclass(frozen=True)
class ModelRefit:
    """What ``stale_only`` did with one model.

    ``n_rows`` is the number of molecule rows the model holds and ``n_stale`` how many of
    them were stale, both counted by row (``molecule_id``), so a ``molecule_key`` shared by
    two rows (§7.10) counts twice. ``refit`` is the new model, or ``None`` when the model was
    left as it was: no row was stale, or the model was ``imported`` from standalone tMAVEN.
    An imported model stores no fit configuration Tether can repeat, so ``stale_only``
    never refits one, stale or not. ``moved_keys`` are the members a new trace generation
    moved, which the refit left out
    ([`refit_membership`][tether.project.idealize.refit_membership], #1284).
    """

    model_name: str
    n_rows: int
    n_stale: int
    refit: StoredIdealization | None
    imported: bool = False
    moved_keys: tuple[str, ...] = ()

    @property
    def n_current(self) -> int:
        """Rows whose inputs had not changed since the fit."""
        return self.n_rows - self.n_stale


@dataclasses.dataclass(frozen=True)
class IdealizeResult:
    """The outcome of an ``idealize`` command.

    ``fitted`` is the stored model of an ordinary run (``None`` with ``stale_only``);
    ``refits`` holds one [`ModelRefit`][] for each model a ``stale_only`` run checked.
    """

    project: Path
    fitted: StoredIdealization | None = None
    refits: tuple[ModelRefit, ...] = ()
    #: How many undecided molecules a finished curation left out of the fit (#1927).
    undecided_left_out: int = 0


def parse_nstates_grid(text: str) -> tuple[int, ...]:
    """Read ``"1,2,3,4"`` as ``(1, 2, 3, 4)``; raise `ValueError` if it is not one.

    Every entry must be a positive integer, and an entry may appear only once.
    """
    parts = [p.strip() for p in text.split(",")]
    try:
        grid = tuple(int(p) for p in parts)
    except ValueError:
        raise ValueError(
            f"nstates grid must be comma-separated whole numbers, got {text!r}"
        ) from None
    if not grid or any(k < 1 for k in grid):
        raise ValueError(f"every state count in the grid must be 1 or more, got {text!r}")
    if len(set(grid)) != len(grid):
        raise ValueError(f"the nstates grid names a state count twice: {text!r}")
    return grid


#: The options a ``stale_only`` run must leave at their defaults: a refit reuses the
#: configuration the model stored (``reidealize``), so a value here would be ignored.
_FIT_OPTIONS = ("method", "nstates", "nstates_grid", "seed")


def _refuse_stale_only_options(request: IdealizeRequest) -> None:
    named = [name for name in _FIT_OPTIONS if getattr(request, name) is not None]
    if request.conditions:
        named.append("conditions")
    if request.include_rejected:
        named.append("include_rejected")
    if request.overwrite:
        named.append("overwrite")
    if named:
        raise RequestRefused(
            "stale_only refits each model with the configuration it stored, so it takes "
            f"none of: {', '.join(named)}"
        )


def _supervision(request: IdealizeRequest) -> SidecarSupervision:
    from tether.idealize.supervisor import SidecarSupervision

    kwargs: dict[str, Any] = {}
    if request.max_restarts is not None:
        kwargs["max_restarts"] = request.max_restarts
    if request.sidecar_timeout is not None:
        kwargs["timeout"] = request.sidecar_timeout
    if request.sidecar_python is not None:
        kwargs["sidecar_python"] = request.sidecar_python
    try:
        return SidecarSupervision(**kwargs)
    except ValueError as exc:
        raise RequestRefused(str(exc)) from exc


def _probe(supervision: SidecarSupervision) -> ProbeResult:
    """Run the startup liveness probe (a module attribute, so a test can replace it)."""
    from tether.idealize.supervisor import probe_sidecar

    return probe_sidecar(supervision.sidecar_python, timeout=supervision.probe_timeout)


#: The sidecar runner both fits use; ``None`` is the library's own (``run_vbfret``). A
#: private test seam, as ``_runner`` is on the library functions.
_runner: Any = None


@dataclasses.dataclass(frozen=True)
class FitRow:
    """One row of ``/molecules`` as a fit judges it, by its unique ``molecule_id`` (#2221).

    ``state`` is ``"accepted"``, ``"rejected"`` or, for an undecided molecule, what the
    curation of its movie says (ADR-0171): ``"kept"`` or ``"left_out"`` when a finish in
    force keeps it or leaves it out, ``"open"`` when the curation is not finished.
    """

    molecule_id: str
    molecule_key: str
    condition_id: str
    state: str
    movie_id: str = ""


@dataclasses.dataclass(frozen=True)
class FitScope:
    """The rows of a project, or of some of its conditions, that a fit chooses from.

    Each row is judged by itself. A ``molecule_key`` can name several rows (PRD §7.10), and
    one of them can be in another condition or have another label (#2221).
    """

    rows: tuple[FitRow, ...]

    def ids(self, *states: str) -> tuple[str, ...]:
        """Return the ``molecule_id`` of each row in one of ``states``, in the order of ``rows``."""
        return tuple(r.molecule_id for r in self.rows if r.state in states)

    def taken(self, *, accepted_only: bool = False, include_rejected: bool = False) -> list[str]:
        """Return the ``molecule_id`` of each row that a fit takes, in the order it fits them.

        ``tether idealize`` takes every molecule that is not rejected, without the undecided
        ones that a finished curation leaves out. With ``accepted_only``, the rule of the
        application, an undecided molecule joins the accepted ones only when a finished
        curation keeps it. ``include_rejected`` adds the rejected ones.
        """
        rejected = ("rejected",) if include_rejected else ()
        if not accepted_only:
            return list(self.ids("accepted", "kept", "open", *rejected))
        # The application fits the kept ones after the accepted ones, in the order of keys.
        kept = sorted((r for r in self.rows if r.state == "kept"), key=lambda r: r.molecule_key)
        return [*self.ids("accepted"), *(r.molecule_id for r in kept), *self.ids(*rejected)]


def _fit_rows(project: Project) -> list[FitRow]:
    """Judge each row of ``/molecules``, in store order (a read)."""
    from tether.imaging.extract import read_molecules
    from tether.project.curation_finishes import Undecided, finishes_in_force

    def text(value: object) -> str:
        return value.decode("utf-8") if isinstance(value, bytes) else str(value)

    of_rule = {Undecided.KEEP: "kept", Undecided.LEAVE_OUT: "left_out"}
    molecules = read_molecules(project.path)
    finishes = finishes_in_force(project.path)
    rows = []
    for row in molecules[
        ["molecule_id", "molecule_key", "condition_id", "movie_id", "curation_label"]
    ]:
        label = int(row["curation_label"])
        if label:
            state = "accepted" if label > 0 else "rejected"
        else:
            finish = finishes.get(text(row["movie_id"]))
            state = "open" if finish is None else of_rule.get(finish.undecided, "open")
        rows.append(
            FitRow(
                text(row["molecule_id"]),
                text(row["molecule_key"]),
                text(row["condition_id"]),
                state,
                text(row["movie_id"]),
            )
        )
    return rows


def fit_scope(project: Project, conditions: Sequence[str] = ()) -> FitScope:
    """Read the rows a fit of *project*, or of only its *conditions*, chooses from.

    The one selection of every fit (#2221): [`run`][] and [`run_held`][] call it again under
    the project's lock when the fit starts. With *conditions*, the rows are in the order of
    the conditions given; else in store order. Raises
    [`RequestRefused`][tether.services.base.RequestRefused] for a condition that no molecule
    of the project is in.
    """
    rows = _fit_rows(project)
    if not conditions:
        return FitScope(tuple(rows))
    known = list(dict.fromkeys(r.condition_id for r in rows if r.condition_id))
    missing = [c for c in conditions if c not in known]
    if missing:
        names = ", ".join(known) or "none"
        raise RequestRefused(f"no condition {', '.join(missing)} in the project (known: {names})")
    wanted = dict.fromkeys(conditions)
    return FitScope(tuple(r for c in wanted for r in rows if r.condition_id == c))


def fit_scopes(project: Project, conditions: Sequence[str] = ()) -> dict[str | None, FitScope]:
    """Read the [`FitScope`][] of the whole project (``None``) and of each of *conditions*.

    One read of the project for all of them. A condition that no molecule is in has no rows.
    """
    rows = _fit_rows(project)
    scopes: dict[str | None, FitScope] = {None: FitScope(tuple(rows))}
    for condition in conditions:
        scopes[condition] = FitScope(tuple(r for r in rows if r.condition_id == condition))
    return scopes


def _refuse_bad_model_name(name: str, core: Any) -> None:
    """Refuse a model name that is not one plain entry of ``/idealization``.

    The name becomes an HDF5 path under ``/idealization``. A ``/`` in it reaches another
    group (``/traces`` is absolute, so ``--overwrite`` would replace the traces), and a name
    ending in the writer's staging suffix is hidden by ``list_idealizations`` and cleaned
    up by the next write of the shorter name.
    """
    if not name or "/" in name or name in {".", ".."} or name.endswith(core._WRITING_SUFFIX):
        raise RequestRefused(
            f"model name {name!r} is not allowed: give one name with no '/', not '.' or "
            f"'..', and not ending in {core._WRITING_SUFFIX!r}"
        )


# ``nstates_selected_by`` of a model written by the standalone-tMAVEN return leg.
_IMPORTED = "imported"


def _unchanged(checked: list[tuple[str, int, int, bool]]) -> tuple[ModelRefit, ...]:
    """Report a ``stale_only`` run that refitted nothing."""
    return tuple(ModelRefit(name, n, s, None, imported) for name, n, s, imported in checked)


def _check_models(project: Any, names: list[str]) -> list[tuple[str, int, int, bool]]:
    """Count each model's rows and stale rows, and mark the imported ones (read-only)."""
    from tether.project import idealize as core

    checked = []
    for name in names:
        stored = core.read_idealization(project, name)
        imported = stored.nstates_selected_by == _IMPORTED
        checked.append(
            (name, stored.n_molecules, len(core.stale_row_ids(project, stored)), imported)
        )
    return checked


@dataclasses.dataclass(frozen=True)
class _Plan:
    """The checked options of one request: what [`run`][] and [`run_held`][] share."""

    method: str
    grid: tuple[int, ...]
    model_name: str
    supervision: SidecarSupervision


def _plan(request: IdealizeRequest) -> _Plan:
    """Check the options of *request* that need no project; raise `RequestRefused`."""
    from tether.project import idealize as core

    if request.stale_only:
        _refuse_stale_only_options(request)
    method = request.method if request.method is not None else core.MODEL_TYPE_DEFAULT
    if method not in core.IDEALIZE_METHODS:
        raise RequestRefused(
            f"method must be one of {', '.join(core.IDEALIZE_METHODS)}, got {method!r}"
        )
    if request.nstates is not None and request.nstates < 1:
        raise RequestRefused(f"nstates must be 1 or more, got {request.nstates}")
    if request.nstates is not None and request.nstates_grid is not None:
        raise RequestRefused("give a fixed nstates or an nstates grid, not both")
    try:
        grid = (
            core.NSTATES_GRID_DEFAULT
            if request.nstates_grid is None
            else parse_nstates_grid(request.nstates_grid)
        )
    except ValueError as exc:
        raise RequestRefused(str(exc)) from exc
    if request.model_name is not None:
        _refuse_bad_model_name(request.model_name, core)
    # The default model name is the method (idealize_molecules), so the stored name
    # matches the method that ran unless the caller names it.
    return _Plan(method, grid, request.model_name or method, _supervision(request))


def _precheck(
    request: IdealizeRequest, plan: _Plan, project: Any
) -> tuple[list[str], IdealizeResult | None]:
    """Refuse what the project refuses, before the sidecar or the lock is touched.

    Returns the models a ``stale_only`` run checks, and an [`IdealizeResult`][] when a
    ``stale_only`` run has nothing to refit (the run then ends there).
    """
    existing = project.list_idealizations()
    if not request.stale_only:
        if plan.model_name in existing and not request.overwrite:
            raise RequestRefused(
                f"{request.project} already has the model {plan.model_name!r}; pass "
                "overwrite to replace it or name another model"
            )
        fit_scope(project, request.conditions)  # refuse an unknown condition
        return [], None
    if request.model_name is not None and request.model_name not in existing:
        raise RequestRefused(f"{request.project} has no model {request.model_name!r}")
    names = [request.model_name] if request.model_name is not None else existing
    # Read-only: count each model's stale rows before the sidecar or the lock is
    # touched, so a project with nothing to refit needs neither. The count is taken
    # again under the lock, since another writer may change the project first.
    checked = _check_models(project, names)
    if request.model_name is not None and checked[0][3]:
        raise RequestRefused(
            f"the model {request.model_name!r} was imported from standalone tMAVEN, "
            "so stale_only cannot refit it; hand its molecules to tMAVEN again and "
            "import the new fit"
        )
    if not any(n_stale and not imported for _, _, n_stale, imported in checked):
        return names, IdealizeResult(project=project.path, refits=_unchanged(checked))
    return names, None


def _condition_of(project: Any, conditions: Sequence[str]) -> FitCondition | None:
    """Return the condition that a fit of *conditions* records: the one it takes, or none."""
    from tether.project.conditions import condition_labels
    from tether.project.idealize import FitCondition

    if len(set(conditions)) != 1:
        return None
    condition_id = conditions[0]
    return FitCondition(condition_id, condition_labels(project.path)[condition_id])


def _fits_of(stored: StoredIdealization) -> int:
    """How many sidecar fits a refit of *stored* runs (as `reidealize` chooses them)."""
    from tether.project import idealize as core

    if stored.nstates_selected_by == "fixed":
        return 1
    return len(stored.elbo_by_nstates or core.NSTATES_GRID_DEFAULT)


def _fit(
    request: IdealizeRequest,
    plan: _Plan,
    project: Any,
    names: list[str],
    *,
    accepted_only: bool = False,
    write_guard: Callable[[], None] | None,
    on_fit: Callable[[int, int], None] | None,
    runner_fn: Any = None,
) -> IdealizeResult:
    """Fit, or refit the stale models, with the project's lock held by *project*."""
    from tether.idealize.driver import SidecarError
    from tether.idealize.supervisor import supervise_idealize
    from tether.project import idealize as core
    from tether.project.lock import LockError

    supervision = plan.supervision
    seam = runner_fn if runner_fn is not None else _runner
    runner: dict[str, Any] = {} if seam is None else {"_runner": seam}
    started = [0]
    total = [1]
    if on_fit is not None:
        inner = seam if seam is not None else core.run_vbfret

        def counted(*args: Any, **kwargs: Any) -> Any:
            # Called before each sidecar fit: one fit for each state count of the grid.
            on_fit(started[0], total[0])
            started[0] += 1
            return inner(*args, **kwargs)

        runner = {"_runner": counted}
    try:
        if not request.stale_only:
            # Under the lock, so the fit takes the molecules in the conditions now; the
            # selection before the probe only refused an unknown condition.
            scope = fit_scope(project, request.conditions)
            total[0] = 1 if request.nstates is not None else len(plan.grid)
            condition = _condition_of(project, request.conditions)
            fitted = supervise_idealize(
                core.idealize_molecules,
                project,
                supervision=supervision,
                molecule_ids=scope.taken(
                    accepted_only=accepted_only, include_rejected=request.include_rejected
                ),
                model_type=plan.method,
                nstates=request.nstates,
                nstates_grid=plan.grid,
                model_name=plan.model_name,
                sidecar_python=supervision.sidecar_python,
                timeout=supervision.timeout,
                overwrite=request.overwrite,
                include_rejected=True,  # the scope has judged each row: take exactly these
                require_held_lock=True,
                write_guard=write_guard,
                seed=request.seed,
                condition=condition,
                **runner,
            )
            left_out = len(scope.ids("left_out"))
            return IdealizeResult(project=project.path, fitted=fitted, undecided_left_out=left_out)
        # Under the lock, so the models refitted are the ones stale now.
        if request.model_name is None:
            names = project.list_idealizations()
        checked = _check_models(project, names)
        total[0] = sum(
            _fits_of(core.read_idealization(project, name))
            for name, _, n_stale, imported in checked
            if n_stale and not imported
        )
        refits: list[ModelRefit] = []
        for name, n_rows, n_stale, imported in checked:
            refit = None
            moved: tuple[str, ...] = ()
            if n_stale and not imported:
                moved = core.refit_membership(project, name).moved_keys
                refit = supervise_idealize(
                    core.reidealize,
                    project,
                    name,
                    supervision=supervision,
                    sidecar_python=supervision.sidecar_python,
                    timeout=supervision.timeout,
                    require_held_lock=True,
                    write_guard=write_guard,
                    **runner,
                )
            refits.append(ModelRefit(name, n_rows, n_stale, refit, imported, moved))
        return IdealizeResult(project=project.path, refits=tuple(refits))
    except (SidecarError, LockError) as exc:
        raise CommandFailed(str(exc)) from exc
    except (KeyError, ValueError, FileExistsError) as exc:
        # The selection or the store refused the fit (for example: no molecule left
        # after the rejected ones are dropped). The message is the library's own.
        message = exc.args[0] if isinstance(exc, KeyError) and exc.args else exc
        raise CommandFailed(str(message)) from exc


def _require_sidecar(plan: _Plan) -> None:
    """Nothing is written before this point, and nothing at all when the sidecar is absent."""
    probe = _probe(plan.supervision)
    if not probe.available:
        raise SidecarUnavailable(f"the sidecar is not available: {probe.detail}")


def run(request: IdealizeRequest) -> IdealizeResult:
    """Run *request*.

    Raises [`RequestRefused`][tether.services.base.RequestRefused] before the sidecar is
    started and before any write when the request is not valid: an unknown method or
    condition, a bad state count or grid, a model that exists without ``overwrite``, a
    project that cannot be opened, or fit options combined with ``stale_only``. Raises
    [`SidecarUnavailable`][] when the sidecar cannot start, and
    [`CommandFailed`][tether.services.base.CommandFailed] when the lock cannot be taken or
    a fit fails.
    """
    from tether.project.core import Project
    from tether.project.lock import LockError

    plan = _plan(request)
    try:
        project = Project.open(request.project)
        project.list_idealizations()
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {request.project}: {exc}") from exc
    names, unchanged = _precheck(request, plan, project)
    if unchanged is not None:
        return unchanged
    _require_sidecar(plan)
    try:
        project.acquire_lock()
    except LockError as exc:
        raise CommandFailed(f"cannot take the lock of {request.project}: {exc}") from exc
    try:
        return _fit(request, plan, project, names, write_guard=None, on_fit=None)
    finally:
        project.release_lock()


def run_held(
    request: IdealizeRequest,
    project: Project,
    *,
    accepted_only: bool = False,
    write_guard: Callable[[], None] | None = None,
    on_fit: Callable[[int, int], None] | None = None,
    _runner: Any = None,
) -> IdealizeResult:
    """Run *request* on a *project* handle that already holds the project's lock.

    The application's "Idealize project…" (#625) runs the command this way: its window
    keeps the session lock of the open project, so the command neither takes nor
    releases a lock, and every write checks the exact lock the handle held when the fit
    began (``require_held_lock``). The checks, the probe and the fits are those of
    [`run`][], with the same errors, so the same request stores the same model.

    With ``accepted_only`` the fit takes only the accepted molecules (of ``conditions``) and
    the undecided ones that a finished curation keeps, the rule of the application; else it
    takes what [`run`][] takes ([`FitScope.taken`][tether.services.idealize.FitScope.taken]).
    ``write_guard`` runs immediately before each model is written, after its sidecar fits:
    when it raises, that model is not written. ``on_fit`` is called as
    ``on_fit(done, total)`` before each sidecar fit, ``done`` being the fits already started
    and ``total`` the fits planned (a restart of the sidecar fits again, so ``done`` can
    reach ``total``); an error it raises stops the run before that fit. ``_runner`` replaces
    the module's private sidecar test seam for this run.
    """
    plan = _plan(request)
    names, unchanged = _precheck(request, plan, project)
    if unchanged is not None:
        return unchanged
    _require_sidecar(plan)
    return _fit(
        request,
        plan,
        project,
        names,
        accepted_only=accepted_only,
        write_guard=write_guard,
        on_fit=on_fit,
        runner_fn=_runner,
    )


# --- what a front end reads before a fit (read-only) --------------------------------------


@dataclasses.dataclass(frozen=True)
class ModelFacts:
    """One stored model: its rows, its stale rows, and whether it was imported."""

    n_rows: int
    n_stale: int
    imported: bool


@dataclasses.dataclass(frozen=True)
class FitFacts:
    """What the application's "Idealize project…" shows before a fit (#625).

    ``accepted`` maps ``None`` (every condition) and each condition ID to its number of
    accepted molecules. ``conditions`` is empty unless the project holds several.
    ``sidecar_problem`` is [`sidecar_problem`][]'s answer.
    """

    conditions: tuple[str, ...]
    accepted: dict[str | None, int]
    models: dict[str, ModelFacts]
    sidecar_problem: str | None


def sidecar_problem(sidecar_python: str | None = None) -> str | None:
    """Why the sidecar interpreter cannot be found, or ``None`` when it can.

    The quick check of the interpreter path
    ([`resolve_sidecar_python`][tether.idealize.driver.resolve_sidecar_python]); no process
    starts. A fit still runs the full startup probe before it writes anything.
    """
    from tether.idealize.driver import SidecarError, resolve_sidecar_python

    try:
        resolve_sidecar_python(sidecar_python)
    except SidecarError as exc:
        return str(exc)
    return None


def read_fit_facts(project: Project) -> FitFacts:
    """Read the conditions, the accepted counts, the models and the sidecar of *project*."""
    from tether.project import idealize as core

    rows = _fit_rows(project)
    conditions = tuple(dict.fromkeys(r.condition_id for r in rows if r.condition_id))
    if len(conditions) == 1:
        conditions = ()
    accepted: dict[str | None, int] = dict.fromkeys((None, *conditions), 0)
    for row in rows:
        if row.state == "accepted":
            accepted[None] += 1
            if row.condition_id in accepted:
                accepted[row.condition_id] += 1
    models: dict[str, ModelFacts] = {}
    for name in project.list_idealizations():
        stored = core.read_idealization(project, name)
        models[name] = ModelFacts(
            n_rows=stored.n_molecules,
            n_stale=len(core.stale_row_ids(project, stored)),
            imported=stored.nstates_selected_by == _IMPORTED,
        )
    return FitFacts(conditions, accepted, models, sidecar_problem())


@dataclasses.dataclass(frozen=True)
class StoredPath:
    """What a project stores for the idealized path of one molecule (#2132).

    ``path`` is the per-frame level a stored model gave the molecule, or ``None``.
    ``model_name`` is that model. ``reason`` says why there is no path, and is ``None``
    beside a path. ``any_model`` is ``False`` when the project stores no model at all.
    ``left_out_by`` is the latest newer model that could have taken the molecule and left it
    out, or ``None``: beside it, the path is from an older fit (#2224).
    """

    path: np.ndarray | None = None
    model_name: str | None = None
    reason: str | None = None
    any_model: bool = True
    left_out_by: str | None = None


def stored_path(project_path: str | Path, row: int, molecule_key: str) -> StoredPath:
    """Read the stored idealized path of ``/molecules`` row ``row`` (read-only, #2132).

    Several models can hold the molecule. The one written last is read, as the **States**
    column of the molecule list does. The join is on the row's unique ``molecule_id``, since
    two rows can share a ``molecule_key``; ``molecule_key`` only checks that the row is still
    the molecule the list shows. Only the one row of the path is read, so a selection stays
    quick in a project with many molecules. An ebFRET path stored before #2133 has an extra
    last axis of length 1, which is dropped; any other extra axis gives a reason.

    A newer model that does not hold the molecule is named with the path when it could have
    taken it (#2224): it records the molecule's own condition, or it records none and its
    molecules are from more than one condition, the molecule's own among them, as in a fit of
    the whole project. In a project whose molecules all have the same condition, or none, a
    model that records no condition could have taken each of them (#2478). The conditions of
    the molecules are read only for a newer model that records none.
    """
    import h5py

    from tether.idealize.driver import path_by_frame
    from tether.io.schema import TABLE
    from tether.project.idealize import IDEALIZATION_GROUP, list_idealizations

    def text(value: object) -> str:
        return value.decode("utf-8") if isinstance(value, bytes) else str(value)

    names = list_idealizations(project_path)
    if not names:
        return StoredPath(reason="the project stores no idealization", any_model=False)
    with h5py.File(project_path, "r") as f:
        table = f["molecules"][TABLE]
        record = table[row] if 0 <= row < table.shape[0] else None
        if record is None or text(record["molecule_key"]) != molecule_key:
            return StoredPath(reason="the project file no longer holds the molecule in its row")
        wanted = text(record["molecule_id"])
        fits: list[tuple[str, str, int]] = []
        others: list[tuple[str, str, list[str]]] = []
        for name in names:
            group = f[IDEALIZATION_GROUP][name]
            ids = [text(each) for each in group["molecule_id"][()]]
            written = text(group.attrs.get("created_utc", ""))
            if wanted in ids:
                fits.append((written, name, ids.index(wanted)))
            else:
                others.append((written, name, ids))
        if not fits:
            which = f"model {names[0]}" if len(names) == 1 else "no stored model"
            verb = "did not fit" if len(names) == 1 else "fitted"
            return StoredPath(reason=f"{which} {verb} the molecule")
        created, name, index = max(fits)
        group = f[IDEALIZATION_GROUP][name]
        if "idealized" not in group:
            return StoredPath(model_name=name, reason=f"model {name} stores no path")
        try:
            path = path_by_frame(group["idealized"][index : index + 1], "idealized", name)[0]
        except ValueError:
            why = f"the path that model {name} stores does not have one value for each frame"
            return StoredPath(model_name=name, reason=why)

        own = text(record["condition_id"])
        condition_of: dict[str, str] = {}
        for written, other, ids in sorted(others, reverse=True):
            if written <= created:
                break
            fitted_for = text(f[IDEALIZATION_GROUP][other].attrs.get("condition_id", ""))
            if not fitted_for and not condition_of:
                rows = zip(table["molecule_id"], table["condition_id"], strict=True)
                condition_of = {text(each): text(condition) for each, condition in rows}
            taken = {fitted_for} if fitted_for else {condition_of.get(each) for each in ids}
            # Only one condition, or none, in the whole project: any fit could take them all.
            alike = len(set(condition_of.values())) == 1
            if own in taken and (fitted_for or alike or len(taken - {"", None}) > 1):
                return StoredPath(path=path, model_name=name, left_out_by=other)
        return StoredPath(path=path, model_name=name)
