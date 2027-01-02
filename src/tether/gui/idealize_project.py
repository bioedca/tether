# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Idealize project…" dialog and the whole-project fit it starts (#625, PRD §7.4).

**Process → Idealize project…** in the Curate and correct section, and the **I** key, open
[`IdealizeProjectDialog`][]. The fit it starts is the ``idealize`` service command
([`tether.services.idealize.run_held`][]), the same command as ``tether idealize``, so the
same choices store the same model as
[`idealize_molecules`][tether.project.idealize.idealize_molecules] with the same arguments.
The window runs it on its background-task service (#343), with progress and **Cancel**.

* [`ProjectFit`][] — what the dialog chose: the method, the state count, the molecules and
  whether to refit only the stale model.
* [`read_fit_facts`][tether.services.idealize.read_fit_facts] — what the dialog shows before
  a fit: the conditions, the accepted molecules, the models and their stale rows, and
  whether the sidecar can be found (a read of the service, re-exported here).
* [`fit_refusal`][] — why a choice cannot start, or ``None``.
* [`check_sidecar`][] and [`located_sidecar`][] — whether a file chosen with **Locate…** can
  be the sidecar's Python, and the one stored for this computer (#1971).
* [`fit_project`][] — the fit itself, on the worker thread.
* [`condition_plan`][] — what a fit by condition would do, the plan of
  [`tether.services.condition_fits`][] that the dialog shows before it (#2223).
* [`FitProgress`][] — the stage, the fit count and the elapsed time the dialog shows while
  the fit runs (#1971).
* [`outcome_message`][] — the status line after the fit, and [`fit_summary`][] the summary
  the dialog ends with: the molecules fitted, the model, its states, the molecules skipped and
  why (#1971). [`conditions_message`][] and [`conditions_summary`][] are those of a run that
  makes several models (#2223).

The molecules of a fit are the **accepted** molecules (``curation_label`` > 0). A project with
several conditions has three choices: one shared model for all of them, a fit of one condition,
or a fit of each condition separately, each as a model with a name of its own (#2223). While the
box **Leave rejected molecules out of analysis** is off (#643, PRD §7.5), the rejected molecules
join them; it is on by default, and the dialog states which. An undecided molecule joins them
only when **Finish curation** kept the undecided molecules of its movie (#1927, ADR-0171); the
dialog states the rule of the molecules it fits ([`scope_note`][]), for example "Fitted: accepted
only; 25 undecided left out.". The shared model is stored under the name of its
method (``vbconhmm`` or ``ebhmm``) and replaces a model of that name. "Refit stale only" calls
[`reidealize`][tether.project.idealize.reidealize] for each model of the chosen method that has
a stale molecule, with the settings the model stored. Like the other ``tether.gui``
dialogs, the dialog holds a ``QDialog`` and imports Qt in ``__init__``, so everything else
here needs no Qt.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import time
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.gui import screens
from tether.gui.messages import Place, RefusalMessage, show_refusal
from tether.services.base import RequestRefused, ServiceError
from tether.services.condition_fits import (
    CANCELLED,
    FAILED,
    KEEP_BOTH,
    NOT_STARTED,
    REPLACE,
    SAVED,
    SKIPPED,
    ConditionFit,
    ConditionFitsRequest,
    ConditionFitsResult,
    ConditionPlan,
    FitPlan,
    FitStep,
)
from tether.services.idealize import METHODS as IDEALIZE_METHODS
from tether.services.idealize import (
    FitFacts,
    SidecarUnavailable,
    fit_scopes,
    read_fit_facts,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from pyqtgraph.Qt import QtWidgets

    from tether.gui.tasks import CancelToken, ProgressReport
    from tether.project.core import Project
    from tether.project.curation_finishes import UndecidedRule
    from tether.project.idealize import FitCondition, StoredIdealization
    from tether.services.idealize import IdealizeRequest, IdealizeResult, ModelFacts

__all__ = [
    "METHOD_LABELS",
    "SIDECAR_MISSING",
    "SIDECAR_REFUSAL",
    "SIDECAR_REMEDY",
    "FitOrigin",
    "FitProgress",
    "IdealizeProjectDialog",
    "ProjectFit",
    "accepted_counts",
    "check_sidecar",
    "condition_plan",
    "conditions_message",
    "conditions_summary",
    "fit_project",
    "fit_refusal",
    "fit_summary",
    "format_elapsed",
    "kept_note",
    "located_sidecar",
    "outcome_message",
    "read_fit_facts",
    "read_origins",
    "refit_models",
    "rejected_note",
    "scope_note",
    "skipped_molecules",
    "stored_model",
]

#: The name the dialog and the status line give each method of ``IDEALIZE_METHODS``.
METHOD_LABELS: dict[str, str] = {"vbconhmm": "consensus VB-HMM", "ebhmm": "ebFRET"}

#: What to do when the sidecar cannot be found or did not start, in plain words: it names
#: no environment variable and no keyword argument (#1971).
SIDECAR_REMEDY = (
    "Choose its Python with Locate… in the Idealize project dialog, or see the install guide."
)

#: The dialog's refusal when the sidecar cannot be found (#1971, #1924).
SIDECAR_REFUSAL = RefusalMessage(
    "Tether cannot find the sidecar, the separate environment that every fit runs in",
    "its Python is not in the envs/sidecar folder, where an installer puts it, and no other "
    "place that Tether looks in has one",
    "choose its Python with Locate…, or see the install guide",
)

#: The text of [`SIDECAR_REFUSAL`][], as the dialog shows it.
SIDECAR_MISSING = SIDECAR_REFUSAL.text

#: The page of the documentation that the dialog's install-guide link opens.
INSTALL_GUIDE = "docs/install.md"

#: The largest fixed state count the dialog offers: a bound of the entry field only.
_MAX_FIXED_NSTATES = 20

#: The three choices of **Molecules** (#2223).
_SHARED, _ONE, _EACH = "shared", "one", "each"

#: Why a run of the service stopped after a cancel (``ConditionFitsResult.stopped``).
_RUN_CANCELLED = "the run was cancelled"


@dataclass(frozen=True)
class ProjectFit:
    """The choices of one whole-project fit.

    ``nstates=None`` selects the state count by maximum ELBO over the default grid.
    ``condition=None`` fits the accepted molecules of every condition as one model, and
    ``conditions`` fits each of those conditions separately (#2223). ``model_names`` then gives
    one name for each condition fitted (none = the label of the condition and the method). For
    ``condition``, no name stores the model under ``method``, as a shared fit does; the dialog
    always gives one. ``on_existing`` says what to do when a model has the name already, as in
    [`ConditionFitsRequest`][tether.services.condition_fits.ConditionFitsRequest]. With
    ``include_rejected`` the rejected molecules (of the condition) are fitted too: the box
    **Leave rejected molecules out of analysis** is off (#643). With ``stale_only`` the fit refits
    each stored model of ``method`` that has a stale molecule, or only ``model_names``, with the
    settings it stored, so ``nstates``, the conditions and ``include_rejected`` are not used.
    ``sidecar_python`` is the interpreter chosen with **Locate…** (#1971); ``None`` is the usual
    search.
    """

    method: str = IDEALIZE_METHODS[0]
    nstates: int | None = None
    condition: str | None = None
    stale_only: bool = False
    include_rejected: bool = False
    sidecar_python: str | None = None
    conditions: tuple[str, ...] = ()
    model_names: tuple[str, ...] = ()
    on_existing: str = ""

    def __post_init__(self) -> None:
        """Refuse a method the command does not offer, and a state count below 1."""
        if self.method not in IDEALIZE_METHODS:
            raise ValueError(
                f"method must be one of {', '.join(IDEALIZE_METHODS)}, got {self.method!r}"
            )
        if self.nstates is not None and self.nstates < 1:
            raise ValueError(f"nstates must be 1 or more, got {self.nstates}")


def rejected_note(exclude_rejected: bool) -> str:
    """Return the dialog's line on what the fit does with the rejected molecules (#643)."""
    if exclude_rejected:
        return "Rejected molecules are left out."
    return "Rejected molecules are fitted too."


def check_sidecar(
    path: str | os.PathLike[str] | None, *, platform: str | None = None
) -> tuple[Path | None, str | None]:
    """Whether *path*, chosen with **Locate…**, can be the sidecar's Python (#1971).

    Return ``(interpreter, None)`` when it can, else ``(None, reason)``. A folder is taken as
    the sidecar environment itself, and its Python
    ([`env_interpreter`][tether.gui.env_path.env_interpreter]) is checked instead. The check
    starts no process: it refuses a path that does not exist, a file that is not a Python
    interpreter or cannot be run, and the Python Tether itself runs in. Another environment
    that links to the same base Python is not that one, and is taken (#2148). A fit still runs
    the full startup probe of the sidecar before it writes anything.
    """
    from tether.gui.env_path import env_interpreter

    text = "" if path is None else os.fspath(path).strip()
    if not text:
        return None, "No file was chosen."
    candidate = Path(text)
    if not candidate.is_absolute():
        return None, f"{candidate} is not a full path. Choose the file with Locate…"
    if candidate.is_dir():
        inner = env_interpreter(candidate, platform)
        if not inner.is_file():
            return None, (
                f"The folder {candidate} holds no Python. Choose the python file of the "
                "sidecar environment."
            )
        candidate = inner
    if not candidate.exists():
        return None, f"{candidate} does not exist."
    if not candidate.is_file():
        return None, f"{candidate} is not a file."
    if not candidate.name.lower().startswith("python"):
        return None, (
            f"{candidate.name} is not a Python interpreter. Choose the python file of the "
            "sidecar environment."
        )
    if os.name != "nt" and not os.access(candidate, os.X_OK):
        return None, f"{candidate} cannot be run: it is not marked as a program."
    try:
        # Two environments can link to one file, so the environments are compared too.
        own = os.path.samefile(candidate, sys.executable) and os.path.samefile(
            _environment_folder(candidate), _environment_folder(Path(sys.executable))
        )
    except OSError:
        own = False
    if own:
        return None, (
            "That is the Python Tether itself runs in. The sidecar is a separate environment, "
            "with tMAVEN in it."
        )
    return candidate, None


def _environment_folder(interpreter: Path) -> Path:
    """Return a folder that only the environment *interpreter* starts has (#2148).

    Python looks for ``pyvenv.cfg`` beside the path it is started by, then one folder up, and
    does not follow a link first. That folder is a virtual environment. Without the file, the
    environment is where the interpreter itself is, after its links.
    """
    for folder in (interpreter.parent, interpreter.parent.parent):
        if (folder / "pyvenv.cfg").is_file():
            return folder
    return Path(os.path.realpath(interpreter)).parent


def located_sidecar(preferences_file: Path | None = None) -> Path | None:
    """Return the sidecar interpreter stored with **Locate…**, when it still passes the check.

    ``None`` when none is stored, or when the stored file no longer passes
    [`check_sidecar`][]: the usual search then decides, as before anything was located.
    """
    from tether.gui.preferences import sidecar_python

    stored = sidecar_python(preferences_file)
    if stored is None:
        return None
    interpreter, _reason = check_sidecar(stored)
    return interpreter


def accepted_counts(project: Project, conditions: Sequence[str]) -> dict[str | None, int]:
    """Count the accepted molecules of the project and of each of *conditions* (#1927).

    The same counts as [`read_fit_facts`][tether.services.idealize.read_fit_facts], read again
    when curation changes behind an open dialog.
    """
    scopes = fit_scopes(project, conditions)
    return {condition: len(scope.ids("accepted")) for condition, scope in scopes.items()}


def scope_note(rule: UndecidedRule | None, include_rejected: bool) -> str:
    """Return the dialog's line on the molecules a fit takes, with its undecided rule (#1927).

    *rule* is the [`UndecidedRule`][tether.project.curation_finishes.UndecidedRule] of the
    molecules of the choice ([`undecided_rules`][tether.services.curation_finish.undecided_rules]).
    The fit takes the accepted molecules, the rejected ones while *include_rejected*, and the
    undecided ones that a finished curation keeps.
    """
    if rule is None or not (rule.left_out or rule.kept or rule.open):
        return "Fitted: accepted and rejected." if include_rejected else "Fitted: accepted only."
    text = rule.text(undecided_join=False, include_rejected=include_rejected)
    return f"Fitted: {text}."


@dataclass(frozen=True)
class FitOrigin:
    """Which fit made a stored model: its method, and the one condition it was made for (#2223)."""

    method: str
    condition: FitCondition | None = None


def read_origins(project: Project) -> dict[str, FitOrigin]:
    """Return the [`FitOrigin`][] of each stored model of *project* (a read)."""
    stored = (project.read_idealization(name) for name in project.list_idealizations())
    return {one.model_name: FitOrigin(one.model_type, one.condition) for one in stored}


def refit_models(method: str, models: Iterable[str], origins: Mapping[str, FitOrigin]) -> list[str]:
    """Return which of *models* are fits with *method*, whatever their names (#2223).

    *origins* are those of [`read_origins`][]. A model that has none there is judged by its
    name, the name that a shared fit takes.
    """
    return [
        name for name in models if (origins[name].method if name in origins else name) == method
    ]


def _stale_models(
    method: str, models: Mapping[str, ModelFacts], origins: Mapping[str, FitOrigin]
) -> list[str]:
    """Return the models of *method* that a refit can fit again: stale and not imported."""
    names = refit_models(method, models, origins)
    return [name for name in names if models[name].n_stale and not models[name].imported]


def _nothing_to_fit(include_rejected: bool, where: str = "") -> str:
    if include_rejected:
        return f"No molecule is accepted or rejected{where}. Curate molecules first."
    return f"No molecule is accepted{where}. Accept molecules first."


def fit_refusal(
    fit: ProjectFit,
    facts: FitFacts,
    rejected: Mapping[str | None, int] | None = None,
    kept: Mapping[str | None, int] | None = None,
    origins: Mapping[str, FitOrigin] | None = None,
) -> str | None:
    """Why *fit* cannot start on a project with *facts*, or ``None`` when it can.

    *rejected* counts the rejected molecules like ``facts.accepted``. A fit that includes them
    (**Leave rejected molecules out of analysis** off, #643) can start on rejected molecules
    alone. *kept* counts the undecided molecules a finished curation keeps (#1927), which a fit
    takes too. *origins* say which models a refit reaches ([`refit_models`][]).
    """
    if facts.sidecar_problem is not None:
        # The detail names an environment variable and a keyword argument: the dialog writes
        # it to the log and does not show it (#1971, #1924).
        return SIDECAR_MISSING
    if fit.stale_only:
        names = refit_models(fit.method, facts.models, origins or {})
        if not names:
            return f"The project has no {fit.method} model to refit. Fit the project first."
        if _stale_models(fit.method, facts.models, origins or {}):
            return None
        own = [name for name in names if not facts.models[name].imported]
        if not own:
            return (
                f"The {names[0]} model was imported from standalone tMAVEN, so it cannot be "
                "refitted here. Hand its molecules to tMAVEN again."
            )
        which = f"{own[0]} model" if len(own) == 1 else f"{fit.method} models"
        return f"No molecule of the {which} is stale. Nothing to refit."
    where = "" if fit.condition is None else f" in condition {fit.condition}"
    taken = facts.accepted.get(fit.condition, 0) + (kept or {}).get(fit.condition, 0)
    if fit.include_rejected:
        taken += (rejected or {}).get(fit.condition, 0)
    return None if taken else _nothing_to_fit(fit.include_rejected, where)


def _condition_request(project: Project, fit: ProjectFit) -> ConditionFitsRequest:
    """Return the request of *fit* by condition; with no condition in it, of every condition."""
    return ConditionFitsRequest(
        project=str(project.path),
        conditions=fit.conditions or (() if fit.condition is None else (fit.condition,)),
        model_names=fit.model_names,
        on_existing=fit.on_existing,
        method=fit.method,
        nstates=fit.nstates,
        include_rejected=fit.include_rejected,
        sidecar_python=fit.sidecar_python,
    )


def condition_plan(project: Project, fit: ProjectFit) -> FitPlan:
    """Return what *fit* by condition would do in *project* now (a read, #2223).

    The plan of the service ([`read_plan`][tether.services.condition_fits.read_plan]) with the
    molecules of the application. With no condition in *fit*, it is the plan of every condition.
    """
    from tether.services.condition_fits import read_plan

    return read_plan(_condition_request(project, fit), project, accepted_only=True)


def fit_project(
    project: Project,
    fit: ProjectFit,
    *,
    cancel: CancelToken | None = None,
    progress: ProgressReport | None = None,
    _runner: Any = None,
) -> IdealizeResult | ConditionFitsResult:
    """Run *fit* on *project*, whose handle holds the project's session lock.

    It runs on the worker thread of the window. A cancel stops it before the next sidecar
    fit, or at the latest just before the model is written: the project is then unchanged
    and [`TaskCancelled`][tether.gui.tasks.TaskCancelled] is raised. A cancel that comes
    after the write began is too late, and the fit ends as done.

    A fit of each condition, and a refit of several models, save each model as soon as its fit
    is done (#2223). They return a
    [`ConditionFitsResult`][tether.services.condition_fits.ConditionFitsResult], also after a
    cancel or a failed fit: it says which models are saved.
    """
    from tether.services import idealize as service

    def checkpoint() -> None:
        if cancel is not None:
            cancel.raise_if_cancelled()

    def on_fit(done: int, total: int) -> None:
        checkpoint()
        if progress is not None:
            progress.report(done, total)

    def before_write() -> None:
        checkpoint()
        # A FitProgress shows the stage: the fits are done and the model is being saved.
        writing = getattr(progress, "writing", None)
        if writing is not None:
            writing()

    def run(request: service.IdealizeRequest, **steps: Any) -> IdealizeResult:
        return service.run_held(
            request,
            project,
            accepted_only=True,
            _runner=_runner,
            **{"write_guard": before_write, "on_fit": on_fit, **steps},
        )

    checkpoint()
    result: IdealizeResult | ConditionFitsResult
    if fit.stale_only:
        names = fit.model_names or _names_to_refit(project, fit.method)
        # With names given it runs again the failed refits of a run of several, whose table
        # takes the result, also of only one.
        if fit.model_names or len(names) > 1:
            result = _refit_each(project, fit, names, run, checkpoint, progress)
        else:
            result = run(_refit_request(project, fit, names[0]))
    elif fit.conditions or fit.model_names:
        result = _fit_conditions(project, fit, cancel, progress, _runner)
    else:
        # Read here only to say what to do when there is nothing to fit. The command chooses
        # the molecules again when the fit starts (#2221).
        conditions = () if fit.condition is None else (fit.condition,)
        scope = fit_scopes(project, conditions)[fit.condition]
        if not scope.taken(accepted_only=True, include_rejected=fit.include_rejected):
            where = "" if fit.condition is None else f" in condition {fit.condition}"
            if fit.include_rejected:
                raise ValueError(
                    f"no molecule is accepted or rejected{where}; curate molecules first"
                )
            raise ValueError(f"no molecule is accepted{where}; accept molecules first")
        result = run(
            service.IdealizeRequest(
                project=str(project.path),
                method=fit.method,
                nstates=fit.nstates,
                conditions=conditions,
                # With the box of the dialog off (#643), the rejected molecules join the fit.
                include_rejected=fit.include_rejected,
                overwrite=True,
                sidecar_python=fit.sidecar_python,
            )
        )
    if progress is not None:
        progress.report(1, 1)
    return result


def _fit_conditions(
    project: Project,
    fit: ProjectFit,
    cancel: CancelToken | None,
    progress: ProgressReport | None,
    runner: Any,
) -> IdealizeResult | ConditionFitsResult:
    """Fit one condition, or each of several, with the service that checks each name (#2222).

    A fit of one condition ends as a shared fit does: with its model, or with the error.
    """
    from tether.gui.tasks import TaskCancelled
    from tether.services.base import CommandFailed
    from tether.services.condition_fits import run_held
    from tether.services.idealize import IdealizeResult

    def on_step(step: FitStep) -> None:
        if fit.conditions:
            _report_step(progress, step)
        elif step.saving:
            writing = getattr(progress, "writing", None)
            if writing is not None:
                writing()
        elif progress is not None:
            progress.report(step.fit - 1, step.fits)

    result = run_held(
        _condition_request(project, fit),
        project,
        accepted_only=True,
        cancel=cancel,
        on_step=on_step,
        _runner=runner,
    )
    if fit.conditions:
        return result
    (one,) = result.conditions
    if one.state == FAILED:
        raise CommandFailed(one.reason)
    if one.state != SAVED:
        raise TaskCancelled
    return IdealizeResult(project=project.path, fitted=project.read_idealization(one.model_name))


def _report_step(progress: ProgressReport | None, step: FitStep) -> None:
    """Report *step* of a run that makes several models: its stage, and the part done."""
    if progress is None:
        return
    done = (step.condition - 1) * step.fits + step.fit - (0 if step.saving else 1)
    progress.report(done, step.conditions * step.fits)
    at_step = getattr(progress, "at_step", None)
    if at_step is not None:
        at_step(step)


def _refit_request(project: Project, fit: ProjectFit, name: str) -> IdealizeRequest:
    from tether.services.idealize import IdealizeRequest

    return IdealizeRequest(
        project=str(project.path),
        stale_only=True,
        model_name=name,
        sidecar_python=fit.sidecar_python,
    )


def _names_to_refit(project: Project, method: str) -> list[str]:
    """Return the stale models of *method*, or, with none, the one model to say so about."""
    models, origins = read_fit_facts(project).models, read_origins(project)
    names = _stale_models(method, models, origins)
    return names or [*refit_models(method, models, origins), method][:1]


def _lock_held(project: Project) -> str | None:
    """Return the token of the project's lock now; ``None`` with no lock that can be read."""
    try:
        owner = project.lock_owner()
    except (OSError, RuntimeError):  # a lock file that is not whole
        return None
    return None if owner is None else owner.nonce


def _refit_each(
    project: Project,
    fit: ProjectFit,
    names: Sequence[str],
    run: Callable[..., IdealizeResult],
    checkpoint: Callable[[], None],
    progress: ProgressReport | None,
) -> ConditionFitsResult:
    """Refit each model of *names*, as the service fits each condition: one model, one state.

    A failed refit leaves the others to run. A cancel, a lost lock or a sidecar that cannot
    start ends the run, and the models saved before it stay.
    """
    from tether.gui.tasks import TaskCancelled

    origins = read_origins(project)
    held = _lock_held(project)
    done: list[ConditionFit] = []
    stopped = ""
    for number, name in enumerate(names, 1):
        condition = origins[name].condition if name in origins else None
        row = ConditionFit(
            "" if condition is None else condition.condition_id,
            "All conditions" if condition is None else condition.label,
            name,
            NOT_STARTED,
        )
        if stopped:
            done.append(row)
            continue
        step = FitStep(number, len(names), name, 1, 1)

        def on_fit(started: int, total: int, step: FitStep = step) -> None:
            checkpoint()
            at = min(started + 1, total)
            _report_step(progress, dataclasses.replace(step, fit=at, fits=total))

        def before_write(step: FitStep = step) -> None:
            checkpoint()
            _report_step(progress, dataclasses.replace(step, saving=True))

        try:
            refits = run(
                _refit_request(project, fit, name), write_guard=before_write, on_fit=on_fit
            ).refits
        except TaskCancelled:
            stopped = _RUN_CANCELLED
            row = dataclasses.replace(row, state=CANCELLED)
        except (ServiceError, OSError, ValueError) as exc:
            if isinstance(exc, SidecarUnavailable) and not done:
                raise
            row = dataclasses.replace(row, state=FAILED, reason=str(exc))
            if isinstance(exc, SidecarUnavailable) or _lock_held(project) != held:
                stopped = str(exc)  # no later refit could start, or be stored
        else:
            model = next((r.refit for r in refits if r.refit is not None), None)
            if model is None:
                row = dataclasses.replace(row, state=SKIPPED, reason="no molecule of it is stale")
            else:
                row = dataclasses.replace(
                    row, state=SAVED, n_molecules=model.n_molecules, nstates=model.nstates
                )
        done.append(row)
    return ConditionFitsResult(project.path, fit.method, tuple(done), stopped=stopped)


def stored_model(result: IdealizeResult) -> StoredIdealization | None:
    """Return the model a fit wrote: the fitted one, or the refitted one; else ``None``."""
    if result.fitted is not None:
        return result.fitted
    return next((r.refit for r in result.refits if r.refit is not None), None)


def outcome_message(fit: ProjectFit, result: IdealizeResult) -> str:
    """Return the status line after a fit: method, state count and molecules fitted."""
    label = METHOD_LABELS.get(fit.method, fit.method)
    stored = stored_model(result)
    if fit.stale_only:
        refit = next(iter(result.refits), None)
        if stored is None or refit is None:
            name = fit.method if refit is None else refit.model_name
            return f"Idealize project: no molecule of the {name} model is stale"
        skipped = refit.n_rows - stored.n_molecules
        return (
            f"Refitted the {refit.model_name} model ({label}): {stored.nstates} states, "
            f"{stored.n_molecules} molecules fitted{_stale_part(refit.n_stale, skipped)}"
            + (f", {skipped} skipped" if skipped else "")
        )
    if stored is None:
        return "Idealize project: no model was written"
    what = "the project" if fit.condition is None else "one condition"
    return (
        f"Idealized {what} with {label}: {stored.nstates} states, "
        f"{stored.n_molecules} molecules fitted (model {stored.model_name})"
    )


class FitProgress:
    """How far a running fit is: its stage, its fit count and its elapsed time (#1971).

    The window passes it to the fit as the ``progress`` report, and the dialog reads it on the
    main thread. Each ``report(done, total)`` of [`fit_project`][] is forwarded to *report*,
    the task's own [`ProgressReport`][tether.gui.tasks.ProgressReport], so the status bar
    shows the same progress. Each value is one attribute that the fit replaces, so a read
    sees the old or the new value and needs no lock.
    """

    def __init__(
        self,
        fit: ProjectFit,
        report: ProgressReport | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fit = fit
        self._report = report
        self._clock = clock
        self._started = clock()
        # (stage, fit number, fits planned); the stage is "starting", "fitting" or "writing".
        self._state: tuple[str, int, int] = ("starting", 0, 0)
        # Where a run that makes several models is (#2223).
        self._step: FitStep | None = None

    def forward_to(self, report: ProgressReport | None) -> FitProgress:
        """Forward each report to *report* from now on; return this object."""
        self._report = report
        return self

    @property
    def fraction(self) -> float | None:
        """The part done, as the forwarded report has it, or ``None``."""
        return None if self._report is None else self._report.fraction

    def report(self, done: float, total: float) -> None:
        """Record that ``done`` of ``total`` fits have started, and forward it."""
        if self._report is not None:
            self._report.report(done, total)
        if self._state[0] != "writing" and total > 0:
            planned = int(total)
            # A restart of the sidecar fits again, so ``done`` can reach ``total``.
            self._state = ("fitting", min(int(done) + 1, planned), planned)

    def writing(self) -> None:
        """Record that every fit is done and the model is being saved."""
        self._state = ("writing", self._state[1], self._state[2])

    def at_step(self, step: FitStep) -> None:
        """Record where a run that makes several models is (#2223)."""
        self._step = step

    @property
    def elapsed(self) -> float:
        """The seconds since the fit started."""
        return max(0.0, self._clock() - self._started)

    @property
    def stage(self) -> str:
        """The stage in words, with the count of fits when there is one."""
        if self._step is not None:
            return self._stage_of(self._step)
        stage, number, planned = self._state
        if stage == "starting":
            return "Starting the sidecar…"
        if stage == "writing":
            return "Saving the model…"
        if self._fit.stale_only:
            return f"Refitting the {self._fit.method} model: fit {number} of {planned}"
        if self._fit.nstates is not None:
            return f"Fitting {self._fit.nstates} states"
        return f"Fitting state count {number} of {planned}"

    def _stage_of(self, step: FitStep) -> str:
        """Return for example ``Condition 2 of 3: fitting K = 3 of 4``."""
        what = "Model" if self._fit.stale_only else "Condition"
        at = f"{what} {step.condition} of {step.conditions}"
        if step.saving:
            return f"{at}: saving the model…"
        if self._fit.stale_only:
            return f"{at}: refitting {step.label}, fit {step.fit} of {step.fits}"
        if self._fit.nstates is not None:
            return f"{at}: fitting K = {self._fit.nstates}"
        return f"{at}: fitting K = {step.fit} of {step.fits}"


def format_elapsed(seconds: float) -> str:
    """Return *seconds* as ``m:ss``, or ``h:mm:ss`` from one hour."""
    whole = max(0, int(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


#: Why a molecule of the selection was not fitted, by the key of [`skipped_molecules`][].
_SKIP_REASONS: dict[str, str] = {
    "rejected": "rejected and left out of analysis",
    "undecided": "not accepted yet",
    "left_out": "undecided and left out by a finished curation",
    "accepted": "accepted after the fit started",
    "moved": "moved by a new trace generation",
}


def skipped_molecules(
    project: Project, fit: ProjectFit, result: IdealizeResult, keys: Sequence[str]
) -> dict[str, int]:
    """Count the molecules of *fit*'s selection that the stored model left out, by reason.

    *keys* are the ``molecule_key`` of every molecule of the project (the window's list). The
    selection is all of them, or those of the condition. Each molecule is classed by its own
    row ([`fit_scopes`][tether.services.idealize.fit_scopes]), so two that share a key count
    as two (#2221). A refit leaves out only the members that a new trace generation moved
    ([`refit_membership`][tether.project.idealize.refit_membership]).
    """
    if fit.stale_only:
        refit = next(iter(result.refits), None)
        if refit is None or refit.refit is None:
            return {}
        moved = refit.n_rows - refit.refit.n_molecules
        return {"moved": moved} if moved else {}
    stored = stored_model(result)
    fitted = set() if stored is None else set(stored.molecule_ids)
    listed = set(keys)
    conditions = () if fit.condition is None else (fit.condition,)
    counts: dict[str, int] = {}
    for row in fit_scopes(project, conditions)[fit.condition].rows:
        if row.molecule_id in fitted or row.molecule_key not in listed:
            continue
        reason = "undecided" if row.state in ("open", "kept") else row.state
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def _skipped_line(skipped: Mapping[str, int]) -> str:
    parts = [
        f"{count} {_SKIP_REASONS.get(reason, reason)}"
        for reason, count in skipped.items()
        if count > 0
    ]
    return f"Skipped: {', '.join(parts)}." if parts else "Skipped: none."


def _stale_part(n_stale: int, skipped: int) -> str:
    """Return the words on the stale molecules of a refit, after its count of molecules fitted.

    A molecule that the refit *skipped* can be one of the stale ones, so they are then not
    said to be among the fitted ones (#2348).
    """
    if skipped:
        return f"; {n_stale} {'was' if n_stale == 1 else 'were'} stale before the refit"
    return f", {n_stale} of them stale"


def fit_summary(fit: ProjectFit, result: IdealizeResult, skipped: Mapping[str, int]) -> str:
    """Return the summary the dialog ends with (#1971).

    It gives the molecules fitted, the model and its state count, and the molecules skipped
    and why ([`skipped_molecules`][]).
    """
    label = METHOD_LABELS.get(fit.method, fit.method)
    stored = stored_model(result)
    if fit.stale_only:
        refit = next(iter(result.refits), None)
        if stored is None or refit is None:
            name = fit.method if refit is None else refit.model_name
            return f"No molecule of the {name} model was stale, so nothing was refitted."
        return (
            f"Refitted {stored.n_molecules} molecules with {label}"
            f"{_stale_part(refit.n_stale, sum(skipped.values()))}. "
            f"Model {stored.model_name}: {stored.nstates} states.\n"
            f"{_skipped_line(skipped)}"
        )
    if stored is None:
        return "The fit ended without writing a model."
    how = "fixed" if stored.nstates_selected_by == "fixed" else "chosen by the largest ELBO"
    return (
        f"Fitted {stored.n_molecules} molecules with {label}. Model {stored.model_name}: "
        f"{stored.nstates} states ({how}).\n{_skipped_line(skipped)}"
    )


def _plain_reason(reason: str) -> str:
    """Return *reason* for the dialog: a sidecar that is not there names no variable (#1971)."""
    if any(text in reason for text in ("sidecar_python", "TETHER_", "sidecar is not available")):
        return f"the sidecar did not start. {SIDECAR_REMEDY}"
    return reason


def _saved_and_not(fit: ProjectFit, result: ConditionFitsResult, *, reasons: bool) -> str:
    """Say which conditions, or which refitted models, are saved and which are not."""

    def name(one: ConditionFit) -> str:
        return one.model_name if fit.stale_only else one.label

    def why(one: ConditionFit) -> str:
        return f"{one.state}: {one.reason}" if reasons and one.state == FAILED else one.state

    saved = ", ".join(name(one) for one in result.in_state(SAVED))
    unsaved = ", ".join(f"{name(one)} ({why(one)})" for one in result.unsaved)
    parts = [f"saved {saved}" if saved else "", f"not saved {unsaved}" if unsaved else ""]
    return "; ".join(filter(None, parts))


def _how_it_ended(result: ConditionFitsResult) -> str:
    if result.stopped == _RUN_CANCELLED:
        return "cancelled"
    if result.stopped:
        return "stopped before its end"
    return "ended with a failure"


def _all_saved(fit: ProjectFit, result: ConditionFitsResult) -> str:
    n = len(result.in_state(SAVED))
    models = "1 model" if n == 1 else f"{n} models"
    label = METHOD_LABELS.get(fit.method, fit.method)
    if fit.stale_only:
        return f"Refitted {models} with {label}"
    return f"Fitted each condition separately with {label}: {models} saved"


def conditions_message(fit: ProjectFit, result: ConditionFitsResult) -> str:
    """Return the status line after a run that makes several models (#2223).

    It names what is saved and what is not, with the reason of each failure. It says that the
    project is unchanged only when nothing was saved.
    """
    if not result.unsaved:
        return _all_saved(fit, result)
    text = f"Idealize project {_how_it_ended(result)}: "
    if not result.in_state(SAVED):
        text += "the project is unchanged; "
    return text + _saved_and_not(fit, result, reasons=True)


def conditions_summary(fit: ProjectFit, result: ConditionFitsResult) -> str:
    """Return the text above the result table of the dialog (#2223)."""
    if not result.unsaved:
        lines = [f"{_all_saved(fit, result)}."]
    else:
        said = _saved_and_not(fit, result, reasons=False)
        ended = _how_it_ended(result)
        lines = [f"The run {'was ' * (ended == 'cancelled')}{ended}: {said}."]
        if not result.in_state(SAVED):
            lines.append("The project is unchanged.")
        if result.stopped and result.stopped != _RUN_CANCELLED:
            lines.append(f"It stopped because {_plain_reason(result.stopped).rstrip('.')}.")
    lines += _plan_notes(result.n_no_condition, result.warnings)
    return "\n".join(lines)


def _plan_notes(n_no_condition: int, warnings: Iterable[str]) -> list[str]:
    """Return what the dialog says of a fit of each condition, before it and after it."""
    lines = []
    if n_no_condition:
        lines.append(
            "1 molecule has no condition, so no condition fit takes it."
            if n_no_condition == 1
            else f"{n_no_condition} molecules have no condition, so no condition fit takes them."
        )
    return lines + [f"{text[:1].upper()}{text[1:]}." for text in warnings]


def kept_note(models: Sequence[str]) -> str:
    """Return what a cancelled or failed fit kept: no new model, and the models stored."""
    if not models:
        return "No model was written. The project has no idealization model."
    return f"No model was written. The project keeps its models: {', '.join(models)}."


class _ConditionChoices:
    """The part of the dialog for a fit by condition (#2223).

    It holds the list of **One condition**, the table of **Fit each condition separately**, the
    names of the models, and the choice for a name that a stored model has. What it shows comes
    from *read_plan*, the plan of the service: for each condition its label, its molecules and
    the name of its model. *on_change* is called with ``True`` when the plan must be read again.
    """

    #: How long the typing of a name must rest before the plan is read again, in milliseconds.
    _REST_MS = 250
    #: The rows that the table shows without a scroll bar.
    _ROWS = 6

    def __init__(
        self,
        read_plan: Callable[[ProjectFit], FitPlan],
        on_change: Callable[[bool], object],
        parent: QtWidgets.QWidget,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self.mode = _SHARED
        self._read_plan = read_plan
        self._on_change = on_change
        self._base: tuple[ConditionPlan, ...] = ()
        self._plan: FitPlan | None = None
        self._problem = ""
        self._notes: list[str] = []
        self._off: set[str] = set()  # the conditions whose check box the user cleared
        self._typed: dict[str, str] = {}  # the names the user typed, by condition

        self.one = QtWidgets.QComboBox()
        self.one.setObjectName("idealize-project-condition")
        self.one_name = QtWidgets.QLineEdit()
        self.one_name.setObjectName("idealize-project-model-name")
        self.table = _table(
            ("Condition", "Eligible", "Rejected", "Undecided", "Output model"),
            "idealize-project-conditions",
            "The conditions to fit",
        )
        self.table.setItemDelegateForColumn(0, _check_box_delegate(self.table))
        for column, tip in enumerate(
            (
                "Only a checked condition is fitted.",
                "The molecules that the fit takes now.",
                "The molecules that are rejected.",
                "The undecided molecules. The fit takes one only if a finished curation keeps it.",
                "The name that the model of the condition gets.",
            )
        ):
            self.table.horizontalHeaderItem(column).setToolTip(tip)
        self._edits: dict[str, QtWidgets.QLineEdit] = {}

        self.existing = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(self.existing)
        row.setContentsMargins(0, 0, 0, 0)
        self.keep_both = QtWidgets.QRadioButton("Keep both")
        self.keep_both.setToolTip("The new model gets the next free number in its name.")
        self.replace = QtWidgets.QRadioButton("Replace existing condition fits")
        self.replace.setToolTip("The new model takes the place of the earlier fit.")
        self._answers = QtWidgets.QButtonGroup(self.existing)
        for button in (self.keep_both, self.replace):
            self._answers.addButton(button)
            row.addWidget(button)
        row.addStretch(1)
        self.keep_both.setChecked(True)

        self._timer = QtCore.QTimer(parent)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self._REST_MS)
        # Methods, not closures: a closure over self would keep a closed dialog alive.
        self._timer.timeout.connect(self._reread)
        self.one.currentIndexChanged.connect(self._reread)
        self.one_name.textEdited.connect(self._one_name_typed)
        self.table.itemChanged.connect(self._checked)
        self._answers.buttonToggled.connect(self._answered)

    # --- what the user chose ---------------------------------------------------------------

    def _chosen(self) -> list[ConditionPlan]:
        if self.mode == _ONE:
            return [c for c in self._base if c.condition_id == self.one.currentData()]
        return [c for c in self._base if not c.skipped and c.condition_id not in self._off]

    def _name(self, c: ConditionPlan) -> str:
        return self._typed.get(c.condition_id, c.model_name).strip()

    @property
    def conflicts(self) -> tuple[ConditionPlan, ...]:
        """The conditions to fit whose model has the name of a stored model."""
        plan = self._plan
        return () if plan is None else tuple(c for c in plan.fits if c.existing is not None)

    @property
    def on_existing(self) -> str:
        """What the user chose for the names in use, or ``""``."""
        if self.keep_both.isChecked():
            return KEEP_BOTH
        return REPLACE if self.replace.isChecked() else ""

    def choice(self, fit: ProjectFit) -> ProjectFit:
        """Return *fit* with the conditions chosen, the names and the choice for a name in use."""
        if self.mode == _SHARED:
            return fit
        chosen = self._chosen()
        ids = tuple(c.condition_id for c in chosen)
        one = self.mode == _ONE and ids
        return dataclasses.replace(
            fit,
            condition=ids[0] if one else None,
            conditions=() if one else ids,
            model_names=tuple(self._name(c) for c in chosen),
            on_existing=self.on_existing if self.conflicts else "",
        )

    def preset(self, fit: ProjectFit) -> None:
        """Show the conditions, the names and the choice for a name in use of *fit*."""
        ids = fit.conditions or (() if fit.condition is None else (fit.condition,))
        self._typed.update(zip(ids, fit.model_names, strict=False))
        if fit.conditions:
            self._off = {c.condition_id for c in self._base} - set(ids)
        elif fit.condition is not None:
            self.one.setCurrentIndex(self.one.findData(fit.condition))
        if fit.on_existing == REPLACE:
            self.replace.setChecked(True)

    def refusal(self, include_rejected: bool) -> str:
        """Why the conditions chosen cannot be fitted, or ``""``."""
        if self.mode == _SHARED:
            return ""
        chosen = self._chosen()
        if self._problem:
            return self._problem
        if self.mode == _ONE:
            if any(c.skipped for c in chosen):
                return _nothing_to_fit(include_rejected, f" in condition {chosen[0].label}")
        elif all(c.skipped for c in self._base):
            return _nothing_to_fit(include_rejected, " in a condition")
        if not chosen:
            return "Select at least one condition."
        label_of: dict[str, str] = {}
        for c in chosen:
            name = self._name(c)
            if not name:
                return f"Give a name for the model of {c.label}."
            if name in label_of:
                return (
                    f"{label_of[name]} and {c.label} have the same model name, {name}. "
                    "Give each one a name of its own."
                )
            label_of[name] = c.label
        if self.conflicts and not self.on_existing:
            return "Choose Keep both, or give the new model another name."
        return ""

    def in_use(self) -> str:
        """Return what the dialog says of the names that stored models have, or ``""``."""
        found = self.conflicts
        if not found:
            return ""
        names = [c.existing[0] for c in found if c.existing is not None]
        lines = [f"The project already has the model{'s' * (len(names) > 1)} {', '.join(names)}."]
        lines += [
            f"{name} cannot be replaced: {c.replace_refusal}."
            for name, c in zip(names, found, strict=True)
            if c.replace_refusal
        ]
        if self.on_existing == KEEP_BOTH:
            new = ", ".join(c.model_name for c in found)
            lines.append(f"The new fit{'s are' if len(names) > 1 else ' is'} stored as {new}.")
        return "\n".join(lines)

    def notes(self) -> str:
        """Return the line on the molecules with no condition, and the warnings of the plan."""
        warnings = () if self._plan is None else self._plan.warnings
        return "\n".join([*(self._notes if self.mode == _EACH else ()), *_plan_notes(0, warnings)])

    # --- the plan --------------------------------------------------------------------------

    def read(self, fit: ProjectFit) -> None:
        """Read the plan of *fit* again, and show it."""
        self.stop()
        self._problem = ""
        if self.mode == _SHARED:
            self._plan = None  # so no name in use is asked about: a shared fit has no such choice
            return
        try:
            every = self._read_plan(fit)
            self._base = every.conditions
            self._notes = _plan_notes(every.n_no_condition, ())
            self._show()
            choice = self.choice(fit)
            named = choice.model_names and all(choice.model_names)
            # Keep both gives the number that a new model would get; the stored model is there too.
            self._plan = (
                self._read_plan(dataclasses.replace(choice, on_existing=KEEP_BOTH))
                if named
                else None
            )
        except RequestRefused as exc:
            self._plan = None
            self._problem = f"The {exc}."
        except Exception as exc:  # noqa: BLE001 - a read that fails refuses the fit, and says so
            self._plan = None
            self._problem = f"The conditions cannot be read now: {exc}."
        self._show_answers()

    def stop(self, *_args: object) -> None:
        """Forget a read that waits for the typing to rest."""
        self._timer.stop()

    def _reread(self, *_args: object) -> None:
        self._on_change(True)

    def _answered(self, *_args: object) -> None:
        self._on_change(False)

    def _one_name_typed(self, text: str) -> None:
        self._typed[self.one.currentData()] = text
        self._after_typing()

    def _table_name_typed(self, _text: str) -> None:
        for c in self._base:
            edit = self._edits[c.condition_id]
            if edit.isEnabled() and edit.text() != self._typed.get(c.condition_id, c.model_name):
                self._typed[c.condition_id] = edit.text()
        self._after_typing()

    def _after_typing(self) -> None:
        self._problem = ""  # it was about the name before; the next read judges this one
        self._timer.start()
        self._on_change(False)

    def _checked(self, item: Any) -> None:
        from pyqtgraph.Qt import QtCore

        condition_id = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if condition_id is None:
            return
        if item.checkState() == QtCore.Qt.CheckState.Checked:
            self._off.discard(condition_id)
        else:
            self._off.add(condition_id)
        self._on_change(True)

    def _show_answers(self) -> None:
        """Offer **Replace** only for fits of the same conditions; an answer it had is dropped."""
        can = not any(c.replace_refusal for c in self.conflicts)
        self.replace.setEnabled(can)
        dropped = not can and self.replace.isChecked()
        if dropped or (not self.conflicts and not self.on_existing):
            self._answers.blockSignals(True)
            self._answers.setExclusive(False)
            self.replace.setChecked(False)
            self.keep_both.setChecked(not dropped)
            self._answers.setExclusive(True)
            self._answers.blockSignals(False)

    def _show(self) -> None:
        """Show each condition of the plan, and keep what the user chose and typed."""
        from pyqtgraph.Qt import QtCore, QtWidgets

        chosen = self.one.currentData()
        self.one.blockSignals(True)
        self.one.clear()
        for c in self._base:
            self.one.addItem(f"{c.label} ({len(c.molecule_ids)} eligible)", c.condition_id)
        self.one.setCurrentIndex(max(self.one.findData(chosen), 0))
        self.one.blockSignals(False)
        for c in self._chosen() if self.mode == _ONE else ():
            _set_text(self.one_name, self._typed.get(c.condition_id, c.model_name))

        self.table.blockSignals(True)
        if list(self._edits) != [c.condition_id for c in self._base]:
            self.table.setRowCount(0)
            self.table.setRowCount(len(self._base))
            self._edits = {}
            before: QtWidgets.QWidget = self.table
            for row, c in enumerate(self._base):
                for column in range(4):
                    self.table.setItem(row, column, QtWidgets.QTableWidgetItem())
                self.table.item(row, 0).setData(QtCore.Qt.ItemDataRole.UserRole, c.condition_id)
                edit = QtWidgets.QLineEdit()
                edit.textEdited.connect(self._table_name_typed)
                self.table.setCellWidget(row, 4, edit)
                QtWidgets.QWidget.setTabOrder(before, edit)
                self._edits[c.condition_id] = before = edit
            _fit_rows_in(self.table, self._ROWS)
        flags = QtCore.Qt.ItemFlag
        state = QtCore.Qt.CheckState
        for row, c in enumerate(self._base):
            can, on = not c.skipped, not c.skipped and c.condition_id not in self._off
            numbers = (len(c.molecule_ids), c.n_rejected, c.n_undecided + c.n_left_out)
            for column, text in enumerate((c.label, *map(str, numbers))):
                item = self.table.item(row, column)
                item.setText(text)
                item.setToolTip(c.label if column == 0 else "")
                item.setFlags(
                    (flags.ItemIsSelectable | flags.ItemIsEnabled if can else flags.NoItemFlags)
                    | (flags.ItemIsUserCheckable if column == 0 else flags.NoItemFlags)
                )
            self.table.item(row, 0).setCheckState(state.Checked if on else state.Unchecked)
            edit = self._edits[c.condition_id]
            edit.setEnabled(on)
            # A condition that cannot be fitted says why in the place of its model.
            edit.setPlaceholderText("" if can else "Off: no molecule to fit")
            edit.setAccessibleName(f"Output model of {c.label}")
            edit.setAccessibleDescription(edit.placeholderText())
            _set_text(edit, self._typed.get(c.condition_id, c.model_name) if can else "")
        self.table.blockSignals(False)


def _table(columns: Sequence[str], name: str, accessible: str) -> QtWidgets.QTableWidget:
    """Return an empty table with *columns*, in which the last one takes the free width."""
    from pyqtgraph.Qt import QtWidgets

    table = QtWidgets.QTableWidget(0, len(columns))
    table.setObjectName(name)
    table.setAccessibleName(accessible)
    table.setHorizontalHeaderLabels(list(columns))
    table.verticalHeader().hide()
    table.setMinimumWidth(80 * table.fontMetrics().averageCharWidth())
    table.setTabKeyNavigation(False)  # Tab leaves the table (#2141)
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(len(columns) - 1, QtWidgets.QHeaderView.ResizeMode.Stretch)
    return table


def _check_box_delegate(table: QtWidgets.QTableWidget) -> QtWidgets.QStyledItemDelegate:
    """Return a delegate that gives each box in a cell of *table* the frame of a check box.

    Qt draws a box in a cell with the palette of the table, not with that of ``QCheckBox``, in
    which the theme sets the color of the frame (#2500, #2520). Fusion makes the frame from
    ``Window``, and nothing else that it draws in a cell has that color.
    """
    from pyqtgraph.Qt import QtGui, QtWidgets

    group, window = QtGui.QPalette.ColorGroup, QtGui.QPalette.ColorRole.Window

    class _CheckBoxFrames(QtWidgets.QStyledItemDelegate):
        def initStyleOption(self, option: Any, index: Any) -> None:  # noqa: N802 (Qt override)
            super().initStyleOption(option, index)
            on = bool(option.state & QtWidgets.QStyle.StateFlag.State_Enabled)
            boxes = QtWidgets.QApplication.palette("QCheckBox")
            palette = QtGui.QPalette(option.palette)
            palette.setColor(window, boxes.color(group.Active if on else group.Disabled, window))
            option.palette = palette

    return _CheckBoxFrames(table)


def _fit_rows_in(table: QtWidgets.QTableWidget, most: int) -> None:
    """Make *table* high enough for its rows, for at most *most* of them."""
    table.resizeRowsToContents()
    rows = sum(table.rowHeight(row) for row in range(min(table.rowCount(), most)))
    head = table.horizontalHeader().sizeHint().height()
    table.setMinimumHeight(rows + head + 2 * table.frameWidth())


def _call_on(
    dialog: QtWidgets.QDialog, kinds: Sequence[str], method: weakref.WeakMethod[Any]
) -> None:
    """Call *method* at each event of *kinds* that *dialog* gets, before the dialog has it."""
    from pyqtgraph.Qt import QtCore

    types = {getattr(QtCore.QEvent.Type, kind) for kind in kinds}

    class _OnEvent(QtCore.QObject):
        def eventFilter(self, _watched: Any, event: Any) -> bool:  # noqa: N802 (Qt override)
            if event.type() in types and (call := method()) is not None:
                call()
            return False

    dialog.installEventFilter(_OnEvent(dialog))


def _set_text(edit: QtWidgets.QLineEdit, text: str) -> None:
    """Set *text*, and leave the cursor of a field that has it already."""
    if edit.text() != text:
        edit.setText(text)


class IdealizeProjectDialog:
    """The "Idealize project…" dialog: the choices, the running fit and its summary.

    It shows the method, the state count (automatic or fixed), the molecules (the accepted
    ones) and "Refit stale only". With several conditions and *read_plan*
    ([`condition_plan`][]), the molecules have three choices: one shared model, one condition,
    or a table to fit each condition separately (#2223). When the
    choice cannot start ([`fit_refusal`][]), the reason shows and **Run** is disabled.
    When the sidecar cannot be found it says so in plain words, with **Locate…**, which
    stores the interpreter chosen ([`check_sidecar`][]), and a link to the install guide
    (#1971). While a chosen interpreter is in use, the dialog names it and keeps **Locate…**
    to replace it and **Use the default** to forget it, since a file can pass the check and
    still not start as the sidecar.

    **Run** calls *on_run* with the choice; the window then shows the running fit here
    ([`start_running`][tether.gui.idealize_project.IdealizeProjectDialog.start_running]): its
    stage and count, the elapsed time and **Cancel**. The dialog ends with the summary, or
    with what a cancelled or failed fit kept, and **Show in Analyze**, which calls
    *on_show_analyze* with the name of the model the fit wrote (``None`` when it wrote
    none), so Analyze opens on that model. Without *on_run*,
    **Run** accepts the dialog. A run that makes several models ends with a table of them:
    **Show in Analyze** then opens the one selected, and **Retry failed** runs only the failed
    ones again. Closing the dialog while the fit runs leaves the fit running.
    """

    def __init__(
        self,
        facts: FitFacts,
        *,
        exclude_rejected: bool = True,
        on_exclude_rejected: Callable[[bool], object] | None = None,
        rejected: Mapping[str | None, int] | None = None,
        undecided: Mapping[str | None, UndecidedRule] | None = None,
        origins: Mapping[str, FitOrigin] | None = None,
        read_plan: Callable[[ProjectFit], FitPlan] | None = None,
        sidecar_python: str | os.PathLike[str] | None = None,
        on_run: Callable[[ProjectFit], object] | None = None,
        on_show_analyze: Callable[[str | None], object] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui.about import docs_page_url
        from tether.gui.analysis_section import REJECTED_BOX_TEXT, REJECTED_BOX_TIP

        self._facts = facts
        self._origins = dict(origins or {})
        self._exclude_rejected = exclude_rejected
        self._on_exclude_rejected = on_exclude_rejected
        self._rejected_counts = dict(rejected or {})
        self._undecided = dict(undecided or {})
        self._kept_counts = {c: len(rule.kept) for c, rule in self._undecided.items()}
        self._sidecar: Path | None = None if sidecar_python is None else Path(sidecar_python)
        # The usual search's answer, which "Use the default" returns to.
        self._default_problem = facts.sidecar_problem
        self._sidecar_problem = facts.sidecar_problem
        if self._sidecar is not None:
            self._sidecar_problem = _sidecar_problem(self._sidecar)
        self._on_run = on_run
        self._on_show_analyze = on_show_analyze
        self._written_model: str | None = None
        # The last run that made several models, with its fit (#2223).
        self._several: tuple[ProjectFit, ConditionFitsResult] | None = None
        self._progress: FitProgress | None = None
        self._cancel: Callable[[], object] | None = None
        self._state = "choose"
        dialog = QtWidgets.QDialog(parent)
        dialog.setWindowTitle("Idealize project")
        self._dialog = dialog

        # --- the choices ------------------------------------------------------------------
        self._choose_page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self._choose_page)
        form.setContentsMargins(0, 0, 0, 0)

        self._method = QtWidgets.QComboBox()
        for method in IDEALIZE_METHODS:
            self._method.addItem(f"{METHOD_LABELS.get(method, method)} ({method})", method)
        form.addRow("Method", self._method)

        self._auto = QtWidgets.QRadioButton("Automatic (largest ELBO)")
        self._fixed = QtWidgets.QRadioButton("Fixed")
        self._auto.setChecked(True)
        self._nstates = QtWidgets.QSpinBox()
        self._nstates.setRange(1, _MAX_FIXED_NSTATES)
        self._nstates.setValue(2)
        row = QtWidgets.QHBoxLayout()
        for widget in (self._auto, self._fixed, self._nstates):
            row.addWidget(widget)
        form.addRow("State count", row)

        self._form = form
        self._molecules = QtWidgets.QComboBox()
        self._molecules.setObjectName("idealize-project-molecules")
        self._molecules.addItem(self._shared_text(), _SHARED)
        self._conditions: _ConditionChoices | None = None
        form.addRow("Molecules", self._molecules)
        if facts.conditions and read_plan is not None:
            self._molecules.addItem("One condition", _ONE)
            self._molecules.addItem("Fit each condition separately", _EACH)
            self._conditions = _ConditionChoices(read_plan, self._conditions_changed, dialog)
            form.addRow("Condition", self._conditions.one)
            form.addRow("Model name", self._conditions.one_name)
            form.addRow(self._conditions.table)
        self._condition_notes = QtWidgets.QLabel()
        self._condition_notes.setWordWrap(True)
        self._condition_notes.setObjectName("idealize-project-condition-notes")
        form.addRow("", self._condition_notes)
        self._rejected_box = QtWidgets.QCheckBox(REJECTED_BOX_TEXT)
        self._rejected_box.setObjectName("idealize-project-leave-rejected-out")
        self._rejected_box.setToolTip(REJECTED_BOX_TIP)
        self._rejected_box.setChecked(exclude_rejected)
        self._rejected_box.toggled.connect(self._rejected_toggled)
        form.addRow("", self._rejected_box)
        self._rejected_note = QtWidgets.QLabel(rejected_note(exclude_rejected))
        self._rejected_note.setWordWrap(True)
        self._rejected_note.setObjectName("idealize-project-rejected")
        form.addRow("", self._rejected_note)
        # The rule of the undecided molecules of the choice (#1927, ADR-0171).
        self._scope_note = QtWidgets.QLabel()
        self._scope_note.setWordWrap(True)
        self._scope_note.setObjectName("idealize-project-scope")
        form.addRow("", self._scope_note)

        self._stale_only = QtWidgets.QCheckBox("Refit stale only")
        self._stale_only.setToolTip(
            "Refit each stored model of this method that has a stale molecule, with the "
            "settings it stored."
        )
        form.addRow("", self._stale_only)

        self._replaces = QtWidgets.QLabel()
        self._replaces.setWordWrap(True)
        self._reason = QtWidgets.QLabel()
        self._reason.setWordWrap(True)
        self._reason.setObjectName("idealize-project-reason")

        # --- the sidecar, when it cannot be found (#1971) ---------------------------------
        self._sidecar_row = QtWidgets.QWidget()
        sidecar_layout = QtWidgets.QHBoxLayout(self._sidecar_row)
        sidecar_layout.setContentsMargins(0, 0, 0, 0)
        self._locate = QtWidgets.QPushButton("Locate…")
        self._locate.setObjectName("idealize-project-locate")
        self._locate.setToolTip("Choose the python file of the sidecar environment.")
        self._locate.clicked.connect(self._choose_sidecar)
        self._guide = QtWidgets.QLabel(
            f'<a href="{docs_page_url(INSTALL_GUIDE)}">Install guide</a>'
        )
        self._guide.setObjectName("idealize-project-install-guide")
        self._guide.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self._guide.setOpenExternalLinks(True)
        self._forget = QtWidgets.QPushButton("Use the default")
        self._forget.setObjectName("idealize-project-forget-sidecar")
        self._forget.setToolTip(
            "Forget the Python chosen with Locate…, and look for the sidecar where Tether "
            "looks by default."
        )
        self._forget.clicked.connect(self.forget_sidecar)
        sidecar_layout.addWidget(self._locate)
        sidecar_layout.addWidget(self._forget)
        sidecar_layout.addWidget(self._guide)
        sidecar_layout.addStretch(1)
        self._located = QtWidgets.QLabel()
        self._located.setWordWrap(True)
        self._located.setObjectName("idealize-project-located")
        if self._sidecar is not None:
            # Shown, with Locate… and Use the default, so a stored choice can be replaced
            # even when the sidecar it names does not start.
            self._located.setText(f"Using {self._sidecar}, chosen with Locate…")

        # --- the running fit, and its end (#1971) -----------------------------------------
        self._stage = QtWidgets.QLabel()
        self._stage.setObjectName("idealize-project-stage")
        self._elapsed = QtWidgets.QLabel()
        self._elapsed.setObjectName("idealize-project-elapsed")
        self._summary = QtWidgets.QLabel()
        self._summary.setWordWrap(True)
        self._summary.setObjectName("idealize-project-summary")
        self._results = _table(
            ("Condition", "State", "Molecules fitted", "K", "Model"),
            "idealize-project-results",
            "The result of each condition",
        )
        self._results.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self._results.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        # A reason can be long: its row follows the width of the column.
        self._results.verticalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.ResizeToContents
        )
        self._results.itemSelectionChanged.connect(self._sync_results)
        self._timer = QtCore.QTimer(dialog)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.show_progress)

        buttons = QtWidgets.QDialogButtonBox()
        Role = QtWidgets.QDialogButtonBox.ButtonRole  # noqa: N806 - a Qt enum
        self._ok = buttons.addButton("Run", Role.AcceptRole)
        self._close = buttons.addButton("Cancel", Role.RejectRole)
        self._fit_cancel = buttons.addButton("Cancel", Role.ActionRole)
        self._fit_cancel.setObjectName("idealize-project-cancel-fit")
        self._fit_cancel.setToolTip("Stop the fit before its model is written.")
        self._analyze = buttons.addButton("Show in Analyze", Role.ActionRole)
        self._analyze.setObjectName("idealize-project-show-in-analyze")
        self._retry = buttons.addButton("Retry failed", Role.ActionRole)
        self._retry.setObjectName("idealize-project-retry-failed")
        self._retry.setToolTip("Fit only the failed ones again.")
        self._retry.clicked.connect(self._retry_failed)
        self._ok.clicked.connect(self._run)
        self._close.clicked.connect(dialog.reject)
        self._fit_cancel.clicked.connect(self._cancel_fit)
        self._analyze.clicked.connect(self._show_in_analyze)

        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(self._choose_page, 1)
        layout.addWidget(self._replaces)
        if self._conditions is not None:
            layout.addWidget(self._conditions.existing)
        layout.addWidget(self._reason)
        layout.addWidget(self._sidecar_row)
        layout.addWidget(self._located)
        layout.addWidget(self._stage)
        layout.addWidget(self._elapsed)
        layout.addWidget(self._summary)
        layout.addWidget(self._results, 1)
        # Takes the free height where neither of the two is shown, as during a fit.
        layout.addItem(
            QtWidgets.QSpacerItem(
                0, 0, QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Expanding
            )
        )
        layout.addWidget(buttons)
        # Enter starts the fit (#2141). A button is the dialog's default only once it is in the
        # dialog: made the default before, Qt gave Enter to the first button, **Locate…**.
        self._ok.setDefault(True)

        for signal in (
            self._method.currentIndexChanged,
            self._molecules.currentIndexChanged,
            self._stale_only.toggled,
        ):
            signal.connect(self._choice_changed)
        for signal in (self._auto.toggled, self._nstates.valueChanged):
            signal.connect(self._sync)
        if self._conditions is not None:
            dialog.finished.connect(self._conditions.stop)
        # Qt opens a dialog no wider than two thirds of the screen, and then does not count the
        # lines that its texts wrap to at that width (#2439).
        _call_on(dialog, ("Show",), weakref.WeakMethod(self._grow))
        _call_on(
            dialog,
            ("Resize", "LayoutRequest", "ScreenChangeInternal"),
            weakref.WeakMethod(self._hold),
        )
        self._sync()

    @property
    def dialog(self) -> QtWidgets.QDialog:
        """The ``QDialog`` itself."""
        return self._dialog

    @property
    def ok_button(self) -> QtWidgets.QPushButton:
        """The **Run** button; disabled while the choice cannot start."""
        return self._ok

    @property
    def locate_button(self) -> QtWidgets.QPushButton:
        """**Locate…**, shown while the sidecar cannot be found (#1971)."""
        return self._locate

    @property
    def forget_button(self) -> QtWidgets.QPushButton:
        """**Use the default**, shown while an interpreter chosen with **Locate…** is in use."""
        return self._forget

    @property
    def install_guide(self) -> QtWidgets.QLabel:
        """The link to the install guide, shown with **Locate…** (#1971)."""
        return self._guide

    @property
    def cancel_fit_button(self) -> QtWidgets.QPushButton:
        """**Cancel** of the running fit (#1971)."""
        return self._fit_cancel

    @property
    def analyze_button(self) -> QtWidgets.QPushButton:
        """**Show in Analyze**, shown once a fit has stored its model (#1971)."""
        return self._analyze

    @property
    def retry_button(self) -> QtWidgets.QPushButton:
        """**Retry failed**, shown after a run in which a condition failed (#2223)."""
        return self._retry

    @property
    def conditions_table(self) -> QtWidgets.QTableWidget | None:
        """The table of **Fit each condition separately**, or ``None`` without it (#2223)."""
        return None if self._conditions is None else self._conditions.table

    @property
    def results_table(self) -> QtWidgets.QTableWidget:
        """The table that a run of several models ends with (#2223)."""
        return self._results

    @property
    def state(self) -> str:
        """``"choose"``, ``"running"`` or ``"done"``."""
        return self._state

    @property
    def facts(self) -> FitFacts:
        """The facts of the project the dialog read when it opened."""
        return self._facts

    @property
    def running(self) -> bool:
        """Whether the dialog shows a running fit."""
        return self._state == "running"

    @property
    def reason(self) -> str:
        """Why the choice cannot start, or ``""`` when it can."""
        return self._reason.text()

    @property
    def located(self) -> str:
        """What **Locate…** last did: the file it stored, or why it refused one; else ``""``."""
        return self._located.text()

    @property
    def stage(self) -> str:
        """The stage of the running fit, with its count (#1971)."""
        return self._stage.text()

    @property
    def elapsed(self) -> str:
        """The elapsed time of the running fit (#1971)."""
        return self._elapsed.text()

    @property
    def summary(self) -> str:
        """The summary of the fit, or what a cancelled or failed fit kept (#1971)."""
        return self._summary.text()

    def texts(self) -> list[str]:
        """Every text the dialog shows or offers as a tip now, for the plain-words check."""
        from pyqtgraph.Qt import QtCore, QtWidgets

        widgets: list[Any] = [self._dialog, *self._dialog.findChildren(QtWidgets.QWidget)]
        out: list[str] = [self._dialog.windowTitle()]
        for widget in widgets:
            if not widget.isVisibleTo(self._dialog) and widget is not self._dialog:
                continue
            for getter in ("text", "toolTip", "placeholderText"):
                value = getattr(widget, getter, None)
                if callable(value):
                    text = value()
                    if isinstance(text, str) and text:
                        out.append(text)
            if isinstance(widget, QtWidgets.QComboBox):
                out.extend(widget.itemText(i) for i in range(widget.count()))
            if isinstance(widget, QtWidgets.QTableWidget):
                items = widget.findItems("*", QtCore.Qt.MatchFlag.MatchWildcard)
                out.extend(text for i in items for text in (i.text(), i.toolTip()) if text)
        return out

    def set_exclude_rejected(self, exclude: bool) -> None:
        """Leave the rejected molecules out of the fit, or not, and show it in the box (#643).

        The window calls it while the dialog is open, so the box follows the one of Analyze
        (#1962). *on_exclude_rejected* is told only of a click on the box here.
        """
        exclude = bool(exclude)
        if exclude == self._exclude_rejected:
            return
        self._exclude_rejected = exclude
        blocker = self._rejected_box.blockSignals(True)
        self._rejected_box.setChecked(exclude)
        self._rejected_box.blockSignals(blocker)
        self._rejected_note.setText(rejected_note(exclude))
        self._conditions_changed(True)

    def _rejected_toggled(self, checked: bool) -> None:
        self.set_exclude_rejected(checked)
        if self._on_exclude_rejected is not None:
            self._on_exclude_rejected(checked)

    def set_curation(
        self,
        accepted: Mapping[str | None, int],
        rejected: Mapping[str | None, int],
        undecided: Mapping[str | None, UndecidedRule],
    ) -> None:
        """Follow the curation behind the dialog: a finish, a reopen or a label edit (#1927).

        The dialog is modeless, so curation goes on behind it. Its accepted, rejected and
        kept counts, its table of conditions, its scope line and whether **Run** may start
        follow the project as the fit reads it when it starts.
        """
        self._facts = dataclasses.replace(self._facts, accepted=dict(accepted))
        self._rejected_counts = dict(rejected)
        self._undecided = dict(undecided)
        self._kept_counts = {c: len(rule.kept) for c, rule in self._undecided.items()}
        self._molecules.setItemText(0, self._shared_text())
        self._conditions_changed(True)

    @property
    def rejected_box(self) -> QtWidgets.QCheckBox:
        """**Leave rejected molecules out of analysis**, the choice of the window (#643, #1962)."""
        return self._rejected_box

    @property
    def rejected(self) -> str:
        """Whether the fit leaves the rejected molecules out, as the dialog states it (#643)."""
        return self._rejected_note.text()

    @property
    def scope(self) -> str:
        """The molecules the fit takes, with the rule of the undecided ones, or ``""`` (#1927)."""
        return self._scope_note.text()

    @property
    def replaces(self) -> str:
        """The note that the fit replaces a stored model, or ``""``."""
        return self._replaces.text()

    def set_choice(self, fit: ProjectFit) -> None:
        """Show *fit* in the dialog (a test and a caller use it to preset the choice)."""
        self._method.setCurrentIndex(self._method.findData(fit.method))
        if fit.nstates is None:
            self._auto.setChecked(True)
        else:
            self._fixed.setChecked(True)
            self._nstates.setValue(fit.nstates)
        self._stale_only.setChecked(fit.stale_only)
        mode = _EACH if fit.conditions else _SHARED if fit.condition is None else _ONE
        self._molecules.setCurrentIndex(max(self._molecules.findData(mode), 0))
        if self._conditions is not None and mode != _SHARED:
            self._conditions.preset(fit)
        self._conditions_changed(True)

    def choice(self) -> ProjectFit:
        """Return the fit the dialog shows now."""
        fit = self._shared_choice()
        return fit if self._conditions is None else self._conditions.choice(fit)

    def _shared_choice(self) -> ProjectFit:
        """Return the fit shown, without the conditions."""
        stale_only = self._stale_only.isChecked()
        return ProjectFit(
            method=self._method.currentData(),
            nstates=None if stale_only or self._auto.isChecked() else self._nstates.value(),
            stale_only=stale_only,
            include_rejected=not stale_only and not self._exclude_rejected,
            sidecar_python=None if self._sidecar is None else str(self._sidecar),
        )

    def _shared_text(self) -> str:
        """Return the first choice of **Molecules**, with its count of accepted molecules."""
        count = self._facts.accepted.get(None, 0)
        if self._facts.conditions:
            return f"All conditions, one shared model ({count} accepted)"
        return f"Accepted molecules ({count})"

    def _choice_changed(self, *_args: object) -> None:
        self._conditions_changed(True)

    def _conditions_changed(self, read: bool) -> None:
        """Follow a change of the choices; with *read*, read the plan of the conditions again."""
        choices = self._conditions
        if read and choices is not None and self._state == "choose":
            stale_only = self._stale_only.isChecked()
            choices.mode = _SHARED if stale_only else self._molecules.currentData()
            choices.read(self._shared_choice())
        self._sync()

    def locate(self, path: str | os.PathLike[str] | None) -> str | None:
        """Take *path* as the sidecar's Python and store it; return why not, or ``None``.

        A path that [`check_sidecar`][] refuses changes nothing, and the reason shows. One
        it accepts is stored for this computer
        ([`set_sidecar_python`][tether.gui.preferences.set_sidecar_python]) and used by this
        fit and the next ones. **Run** follows the quick check of the service, which then
        finds the interpreter.
        """
        from tether.gui.preferences import set_sidecar_python

        interpreter, refusal = check_sidecar(path)
        if interpreter is None:
            self._located.setText(f"Not used: {refusal}")
            self._show_state()  # the label is hidden while it has no text
            return refusal
        self._sidecar = interpreter
        self._sidecar_problem = _sidecar_problem(interpreter)
        try:
            set_sidecar_python(interpreter)
        except (OSError, ValueError) as exc:
            self._located.setText(
                f"Using {interpreter} for this fit. It could not be stored for the next one: {exc}"
            )
        else:
            self._located.setText(f"Using {interpreter}. It is stored for the next fits.")
        self._sync()
        return None

    def forget_sidecar(self) -> None:
        """Forget the interpreter chosen with **Locate…**: the usual search decides again."""
        from tether.gui.preferences import set_sidecar_python

        try:
            set_sidecar_python(None)
        except OSError as exc:
            self._located.setText(f"The chosen Python could not be forgotten: {exc}")
            self._show_state()  # the dialog grows to show it whole
            return
        self._sidecar = None
        self._sidecar_problem = self._default_problem
        self._located.setText("Tether looks for the sidecar where it looks by default again.")
        self._sync()

    def start_running(self, progress: FitProgress, cancel: Callable[[], object]) -> None:
        """Show the running fit: its stage and count, the elapsed time and **Cancel**.

        The dialog is modeless from here, so the window stays usable while the fit runs.
        """
        from pyqtgraph.Qt import QtCore

        self._progress = progress
        self._cancel = cancel
        self._state = "running"
        if self._conditions is not None:
            self._conditions.stop()
        if self._dialog.windowModality() != QtCore.Qt.WindowModality.NonModal:
            # The window stays usable while the fit runs; Qt applies a new modality on show.
            shown = self._dialog.isVisible()
            self._dialog.hide()
            self._dialog.setWindowModality(QtCore.Qt.WindowModality.NonModal)
            if shown:
                self._dialog.show()
        self._fit_cancel.setEnabled(True)
        self._show_state()
        # Qt gives the focus of the hidden **Run** to **Cancel**, where the same Enter, held or
        # pressed twice, would stop the fit it started. Tab goes to **Cancel** from here (#2141).
        self._dialog.setFocus()
        self.show_progress()
        self._timer.start()

    def show_finished(
        self, fit: ProjectFit, result: IdealizeResult, skipped: Mapping[str, int]
    ) -> None:
        """End with the summary of a fit that stored its model ([`fit_summary`][])."""
        stored = stored_model(result)
        self._written_model = None if stored is None else stored.model_name
        self._end(fit_summary(fit, result, skipped), analyze=stored is not None)

    def show_conditions(self, fit: ProjectFit, result: ConditionFitsResult) -> None:
        """End with the table of a run that made several models (#2223).

        After **Retry failed** the table keeps the rows of the run before, so it still says how
        each condition ended. One that a cancel did not let run again stays failed.
        """
        if self._several is not None:
            fit, result = self._several[0], _with_retry(*self._several, result)
        self._several = (fit, result)
        self._fill_results(fit, result)
        self._end(conditions_summary(fit, result), analyze=True)

    def show_cancelled(self, models: Sequence[str]) -> None:
        """End with what a cancelled fit kept."""
        self._end(f"The fit was cancelled. {kept_note(models)}", analyze=bool(models))

    def show_failed(self, message: str, models: Sequence[str]) -> None:
        """End with why the fit failed, and what it kept."""
        self._end(f"The fit failed: {message} {kept_note(models)}", analyze=bool(models))

    def _fill_results(self, fit: ProjectFit, result: ConditionFitsResult) -> None:
        from pyqtgraph.Qt import QtWidgets

        table = self._results
        table.setRowCount(0)
        table.setRowCount(len(result.conditions))
        for row, one in enumerate(result.conditions):
            saved = one.state == SAVED
            reason = _plain_reason(one.reason) if one.state in (FAILED, SKIPPED) else ""
            state = f"{one.state}: {reason}" if reason else one.state
            for column, text in enumerate(
                (
                    one.label,
                    state,
                    str(one.n_molecules) if saved else "",
                    str(one.nstates) if saved else "",
                    one.model_name if saved or fit.stale_only else "",
                )
            ):
                item = QtWidgets.QTableWidgetItem(text)
                item.setToolTip(text)
                table.setItem(row, column, item)
        saved_rows = [r for r, one in enumerate(result.conditions) if one.state == SAVED]
        table.selectRow(saved_rows[0] if saved_rows else 0)
        # The State column, which can hold a reason, takes the free width, and its text wraps.
        mode = QtWidgets.QHeaderView.ResizeMode
        header = table.horizontalHeader()
        header.setSectionResizeMode(4, mode.ResizeToContents)
        header.setSectionResizeMode(1, mode.Stretch)
        _fit_rows_in(table, 6)

    def _selected_model(self) -> str | None:
        """Return the saved model of the selected row of the result table, or ``None``."""
        row = self._results.currentRow()
        if self._several is None or not self._results.selectedItems():
            return None
        one = self._several[1].conditions[row]
        return one.model_name if one.state == SAVED else None

    def _sync_results(self) -> None:
        if self._state != "done" or self._several is None:
            return
        self._written_model = self._selected_model()
        self._analyze.setEnabled(
            self._written_model is not None and self._on_show_analyze is not None
        )

    def _retry_failed(self) -> None:
        """Run only the failed conditions, or refits, of the last run again (#2223)."""
        if self._several is None or self._on_run is None:
            return
        fit, result = self._several
        failed = result.in_state(FAILED)
        self._on_run(
            dataclasses.replace(
                fit,
                conditions=() if fit.stale_only else tuple(c.condition_id for c in failed),
                model_names=tuple(c.model_name for c in failed),
                include_rejected=not fit.stale_only and not self._exclude_rejected,
            )
        )

    def _end(self, text: str, *, analyze: bool) -> None:
        self._timer.stop()
        self._state = "done"
        self._summary.setText(text)
        self._analyze.setEnabled(analyze and self._on_show_analyze is not None)
        self._sync_results()
        self._show_state()

    def _show_state(self) -> None:
        choose = self._state == "choose"
        running = self._state == "running"
        done = self._state == "done"
        for widget in (self._choose_page, self._reason, self._ok):
            widget.setVisible(choose)
        self._replaces.setVisible(choose and bool(self._replaces.text()))
        self._condition_notes.setVisible(bool(self._condition_notes.text()))
        if self._conditions is not None:
            mode = self._conditions.mode
            for part, shown in (
                (self._conditions.one, mode == _ONE),
                (self._conditions.one_name, mode == _ONE),
                (self._conditions.table, mode == _EACH),
            ):
                self._form.setRowVisible(part, shown)
            self._conditions.existing.setVisible(choose and bool(self._conditions.conflicts))
        missing = choose and self._sidecar_problem is not None
        chosen = choose and self._sidecar is not None
        # Locate… stays while a chosen Python is in use: it may not start (#1971 review).
        for widget in (self._sidecar_row, self._locate):
            widget.setVisible(missing or chosen)
        self._guide.setVisible(missing)
        self._forget.setVisible(chosen)
        self._located.setVisible(choose and bool(self._located.text()))
        for widget in (self._stage, self._elapsed, self._fit_cancel):
            widget.setVisible(running)
        self._summary.setVisible(done)
        self._analyze.setVisible(done)
        several = done and self._several is not None
        self._results.setVisible(several)
        self._retry.setVisible(several and bool(self._several[1].in_state(FAILED)))
        self._close.setText("Cancel" if choose else "Close")
        self._grow()

    def _grow(self) -> None:
        """Make the dialog high enough for what it shows now, and never lower than it is."""
        if not self._dialog.isVisible():
            return
        for widget in (self._choose_page, self._dialog):
            widget.layout().activate()
        layout, size = self._dialog.layout(), self._dialog.size()
        need = layout.totalHeightForWidth(size.width())
        if need > size.height():
            self._dialog.resize(size.width(), need)

    def _hold(self) -> None:
        """Let nobody make the dialog so low, at its width, that a text is cut (#2524).

        The least height that Qt gives a dialog does not count the lines that its texts wrap to.
        Where they need more than the free height of the screen, that height is the least one, so
        that the buttons can be reached.
        """
        dialog = self._dialog
        if not dialog.isVisible():
            return
        frame = dialog.frameGeometry().height() - dialog.height()
        room = screens.screen_of(dialog).availableGeometry().height() - frame
        dialog.setMinimumHeight(
            min(dialog.layout().totalMinimumHeightForWidth(dialog.width()), room)
        )

    def show_progress(self) -> None:
        """Show the stage and the elapsed time now; a timer calls it twice a second."""
        if self._progress is None:
            return
        self._stage.setText(self._progress.stage)
        self._elapsed.setText(f"Elapsed {format_elapsed(self._progress.elapsed)}")

    def _choose_sidecar(self) -> None:
        from pyqtgraph.Qt import QtWidgets

        start = "" if self._sidecar is None else str(self._sidecar.parent)
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self._dialog, "Locate the sidecar's Python", start
        )
        if path:
            self.locate(path)

    def _run(self) -> None:
        if not self._ok.isEnabled():
            return
        if self._conditions is not None:
            # The project, or a name typed just now, can differ from the last read.
            asked = {c.existing for c in self._conditions.conflicts}
            self._conditions_changed(True)
            new = {c.existing for c in self._conditions.conflicts} - asked
            if new or not self._ok.isEnabled():
                return  # a name in use that the dialog did not ask about, or a new refusal
        fit = self.choice()
        if self._on_run is None:
            self._dialog.accept()
            return
        self._on_run(fit)

    def _cancel_fit(self) -> None:
        if self._cancel is not None:
            self._fit_cancel.setEnabled(False)
            self._stage.setText("Cancelling: the fit stops before its model is written…")
            self._cancel()

    def _show_in_analyze(self) -> None:
        if self._on_show_analyze is not None:
            self._on_show_analyze(self._written_model)
        self._dialog.accept()

    def _sync(self, *_args: object) -> None:
        stale_only = self._stale_only.isChecked()
        for widget in (self._auto, self._fixed, self._molecules):
            widget.setEnabled(not stale_only)
        self._nstates.setEnabled(not stale_only and self._fixed.isChecked())
        fit = self._shared_choice()
        choices = self._conditions
        if choices is not None and choices.mode != _SHARED:
            self._replaces.setText(choices.in_use())
            self._condition_notes.setText(choices.notes())
        else:
            self._replaces.setText(self._shared_note(fit))
            self._condition_notes.setText("")
        facts = dataclasses.replace(self._facts, sidecar_problem=self._sidecar_problem)
        each = choices is not None and choices.mode == _EACH
        condition = self.choice().condition
        rule = self._undecided.get(condition)
        self._scope_note.setText(
            "" if stale_only or each else scope_note(rule, fit.include_rejected)
        )
        # The table counts the molecules of each condition in place of this line.
        self._scope_note.setVisible(not stale_only and not each)
        if choices is None or choices.mode == _SHARED:
            refusal = fit_refusal(
                fit, facts, self._rejected_counts, self._kept_counts, self._origins
            )
        else:
            refusal = choices.refusal(fit.include_rejected) or None
        problem = facts.sidecar_problem
        if problem is not None:
            show_refusal(
                dataclasses.replace(SIDECAR_REFUSAL, details=(problem,)),
                Place.INLINE,
                self._reason,
            )
        else:
            self._reason.setText(refusal or "")
        self._ok.setEnabled(refusal is None and problem is None)
        self._show_state()

    def _shared_note(self, fit: ProjectFit) -> str:
        """Return which stored models a shared fit replaces, or a refit fits again."""
        models = self._facts.models
        if not fit.stale_only:
            if fit.method in models:
                return f"The fit replaces the stored {fit.method} model."
            return ""
        names = _stale_models(fit.method, models, self._origins)
        if not names:
            return ""
        parts = ", ".join(f"{n} ({models[n].n_stale} of {models[n].n_rows} stale)" for n in names)
        return f"The refit replaces: {parts}."


def _with_retry(
    fit: ProjectFit, before: ConditionFitsResult, retry: ConditionFitsResult
) -> ConditionFitsResult:
    """Return *before* with the outcome of its failed rows that *retry* ran again (#2223)."""

    def key(one: ConditionFit) -> str:
        return one.model_name if fit.stale_only else one.condition_id

    ran = {key(one): one for one in retry.conditions if one.state not in (CANCELLED, NOT_STARTED)}
    return dataclasses.replace(
        before,
        conditions=tuple(ran.get(key(one), one) for one in before.conditions),
        stopped=retry.stopped,
    )


def _sidecar_problem(interpreter: Path) -> str | None:
    """Return the service's quick check of *interpreter*: why it cannot be used, or ``None``.

    It is read through the module, so a test can replace it.
    """
    from tether.services import idealize as service

    return service.sidecar_problem(str(interpreter))
