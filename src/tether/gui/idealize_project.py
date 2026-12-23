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
* [`FitProgress`][] — the stage, the fit count and the elapsed time the dialog shows while
  the fit runs (#1971).
* [`stored_path`][] — the stored path of one molecule, which the trace panel draws, or why
  there is none (#2132).
* [`outcome_message`][] — the status line after the fit, and [`fit_summary`][] the summary
  the dialog ends with: the molecules fitted, the model, its states, the molecules skipped and
  why (#1971).

The molecules of a fit are the **accepted** molecules (``curation_label`` > 0), or those of
one condition when the project holds several. While the **Exclude rejected** box of the
Molecules panel is off (#643, PRD §7.5), the rejected molecules join them; it is on by
default, and the dialog states which. An undecided molecule joins them only when
**Finish curation** kept the undecided molecules of its movie (#1927, ADR-0171); the dialog
states the rule of the molecules it fits ([`scope_note`][]), for example "Fitted: accepted
only; 25 undecided left out.". The model is stored under the name of its
method (``vbconhmm`` or ``ebhmm``) and replaces a model of that name. "Refit stale only" calls
[`reidealize`][tether.project.idealize.reidealize] for the model of the chosen method when a
molecule of it is stale, with the settings the model stored. Like the other ``tether.gui``
dialogs, the dialog holds a ``QDialog`` and imports Qt in ``__init__``, so everything else
here needs no Qt.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.gui.messages import Place, RefusalMessage, show_refusal
from tether.services.idealize import METHODS as IDEALIZE_METHODS
from tether.services.idealize import FitFacts, accepted_keys, read_fit_facts

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    import numpy as np
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.tasks import CancelToken, ProgressReport
    from tether.project.core import Project
    from tether.project.curation_finishes import UndecidedRule
    from tether.project.idealize import StoredIdealization
    from tether.services.idealize import IdealizeResult

__all__ = [
    "METHOD_LABELS",
    "SIDECAR_MISSING",
    "SIDECAR_REFUSAL",
    "SIDECAR_REMEDY",
    "FitProgress",
    "IdealizeProjectDialog",
    "ProjectFit",
    "StoredPath",
    "accepted_counts",
    "check_sidecar",
    "fit_project",
    "fit_refusal",
    "fit_summary",
    "format_elapsed",
    "kept_keys",
    "kept_note",
    "located_sidecar",
    "outcome_message",
    "read_fit_facts",
    "rejected_note",
    "scope_note",
    "skipped_molecules",
    "stored_model",
    "stored_path",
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


@dataclass(frozen=True)
class ProjectFit:
    """The choices of one whole-project fit.

    ``nstates=None`` selects the state count by maximum ELBO over the default grid.
    ``condition=None`` fits the accepted molecules of every condition. With
    ``include_rejected`` the rejected molecules (of the condition) are fitted too: the
    **Exclude rejected** box is off (#643). With ``stale_only`` the fit refits the stored
    model of ``method`` with the settings it stored, so ``nstates``, ``condition`` and
    ``include_rejected`` are not used. ``sidecar_python`` is the interpreter chosen with
    **Locate…** (#1971); ``None`` is the usual search.
    """

    method: str = IDEALIZE_METHODS[0]
    nstates: int | None = None
    condition: str | None = None
    stale_only: bool = False
    include_rejected: bool = False
    sidecar_python: str | None = None

    def __post_init__(self) -> None:
        """Refuse a method the command does not offer, and a state count below 1."""
        if self.method not in IDEALIZE_METHODS:
            raise ValueError(
                f"method must be one of {', '.join(IDEALIZE_METHODS)}, got {self.method!r}"
            )
        if self.nstates is not None and self.nstates < 1:
            raise ValueError(f"nstates must be 1 or more, got {self.nstates}")


def rejected_note(exclude_rejected: bool) -> str:
    """Return the dialog's line on the rejected molecules, from **Exclude rejected** (#643)."""
    if exclude_rejected:
        return "Rejected molecules are left out (Exclude rejected is on)."
    return "Rejected molecules are fitted too (Exclude rejected is off)."


def check_sidecar(
    path: str | os.PathLike[str] | None, *, platform: str | None = None
) -> tuple[Path | None, str | None]:
    """Whether *path*, chosen with **Locate…**, can be the sidecar's Python (#1971).

    Return ``(interpreter, None)`` when it can, else ``(None, reason)``. A folder is taken as
    the sidecar environment itself, and its Python
    ([`env_interpreter`][tether.gui.env_path.env_interpreter]) is checked instead. The check
    starts no process: it refuses a path that does not exist, a file that is not a Python
    interpreter or cannot be run, and the Python Tether itself runs in. A fit still runs the
    full startup probe of the sidecar before it writes anything.
    """
    from tether.gui.env_path import env_interpreter

    text = "" if path is None else os.fspath(path).strip()
    if not text:
        return None, "No file was chosen."
    candidate = Path(text)
    if not candidate.is_absolute():
        return None, f"{candidate} is not a full path. Choose the file with Locate…."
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
        own = os.path.samefile(candidate, sys.executable)
    except OSError:
        own = False
    if own:
        return None, (
            "That is the Python Tether itself runs in. The sidecar is a separate environment, "
            "with tMAVEN in it."
        )
    return candidate, None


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
    every = accepted_keys(project)
    counts: dict[str | None, int] = {None: len(every)}
    if conditions:
        by_condition = project.molecules_by_condition()
        for condition in conditions:
            members = set(by_condition.get(condition, ()))
            counts[condition] = sum(1 for key in every if key in members)
    return counts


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


def kept_keys(project: Project, condition: str | None = None) -> list[str]:
    """Return the undecided molecules that a finished curation keeps, in key order (#1927).

    With *condition*, only those of that condition. They join the accepted molecules of a fit.
    """
    from tether.services.curation_finish import undecided_rules

    rules = undecided_rules(project, () if condition is None else (condition,))
    return sorted(rules[condition].kept)


def fit_refusal(
    fit: ProjectFit,
    facts: FitFacts,
    rejected: Mapping[str | None, int] | None = None,
    kept: Mapping[str | None, int] | None = None,
) -> str | None:
    """Why *fit* cannot start on a project with *facts*, or ``None`` when it can.

    *rejected* counts the rejected molecules like ``facts.accepted``. A fit that includes them
    (the **Exclude rejected** box off, #643) can start on rejected molecules alone. *kept*
    counts the undecided molecules a finished curation keeps (#1927), which a fit takes too.
    """
    if facts.sidecar_problem is not None:
        # The detail names an environment variable and a keyword argument: the dialog writes
        # it to the log and does not show it (#1971, #1924).
        return SIDECAR_MISSING
    if fit.stale_only:
        model = facts.models.get(fit.method)
        if model is None:
            return f"The project has no {fit.method} model to refit. Fit the project first."
        if model.imported:
            return (
                f"The {fit.method} model was imported from standalone tMAVEN, so it cannot be "
                "refitted here. Hand its molecules to tMAVEN again."
            )
        if model.n_stale == 0:
            return f"No molecule of the {fit.method} model is stale. Nothing to refit."
        return None
    where = "" if fit.condition is None else f" in condition {fit.condition}"
    taken = facts.accepted.get(fit.condition, 0) + (kept or {}).get(fit.condition, 0)
    if fit.include_rejected:
        if taken + (rejected or {}).get(fit.condition, 0) == 0:
            return f"No molecule is accepted or rejected{where}. Curate molecules first."
        return None
    if taken == 0:
        return f"No molecule is accepted{where}. Accept molecules first."
    return None


def fit_project(
    project: Project,
    fit: ProjectFit,
    *,
    cancel: CancelToken | None = None,
    progress: ProgressReport | None = None,
    _runner: Any = None,
) -> IdealizeResult:
    """Run *fit* on *project*, whose handle holds the project's session lock.

    It runs on the worker thread of the window. A cancel stops it before the next sidecar
    fit, or at the latest just before the model is written: the project is then unchanged
    and [`TaskCancelled`][tether.gui.tasks.TaskCancelled] is raised. A cancel that comes
    after the write began is too late, and the fit ends as done.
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

    if fit.stale_only:
        request = service.IdealizeRequest(
            project=str(project.path),
            stale_only=True,
            model_name=fit.method,
            sidecar_python=fit.sidecar_python,
        )
        keys = None
    else:
        request = service.IdealizeRequest(
            project=str(project.path),
            method=fit.method,
            nstates=fit.nstates,
            overwrite=True,
            sidecar_python=fit.sidecar_python,
        )
        # The undecided molecules a finished curation keeps join the accepted ones (#1927).
        accepted = accepted_keys(project, fit.condition)
        keys = list(dict.fromkeys([*accepted, *kept_keys(project, fit.condition)]))
        where = "" if fit.condition is None else f" in condition {fit.condition}"
        if fit.include_rejected:
            # The Exclude rejected box is off (#643): the rejected molecules join the fit.
            from tether.services.ranking_reject import rejected_keys

            request = dataclasses.replace(request, include_rejected=True)
            keys = list(dict.fromkeys([*keys, *rejected_keys(project, fit.condition)]))
            if not keys:
                raise ValueError(
                    f"no molecule is accepted or rejected{where}; curate molecules first"
                )
        elif not keys:
            raise ValueError(f"no molecule is accepted{where}; accept molecules first")
    checkpoint()
    result = service.run_held(
        request,
        project,
        molecule_keys=keys,
        write_guard=before_write,
        on_fit=on_fit,
        _runner=_runner,
    )
    if progress is not None:
        progress.report(1, 1)
    return result


def stored_model(result: IdealizeResult) -> StoredIdealization | None:
    """Return the model a fit wrote: the fitted one, or the refitted one; else ``None``."""
    if result.fitted is not None:
        return result.fitted
    return next((r.refit for r in result.refits if r.refit is not None), None)


@dataclass(frozen=True)
class StoredPath:
    """What a project stores for the idealized path of one molecule (#2132).

    ``path`` is the per-frame level a stored model gave the molecule, or ``None``.
    ``model_name`` is that model. ``reason`` says why there is no path, and is ``None``
    beside a path. ``any_model`` is ``False`` when the project stores no model at all.
    """

    path: np.ndarray | None = None
    model_name: str | None = None
    reason: str | None = None
    any_model: bool = True


def stored_path(project_path: str | os.PathLike[str], row: int, molecule_key: str) -> StoredPath:
    """Read the stored idealized path of ``/molecules`` row ``row`` (read-only, #2132).

    Several models can hold the molecule. The one written last is read, as the **States**
    column of the molecule list does. The join is on the row's unique ``molecule_id``, since
    two rows can share a ``molecule_key``; ``molecule_key`` only checks that the row is still
    the molecule the list shows. Only the one row of the path is read, so a selection stays
    quick in a project with many molecules.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.idealize import (  # noqa: PLC0415
        IDEALIZATION_GROUP,
        list_idealizations,
    )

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
        for name in names:
            group = f[IDEALIZATION_GROUP][name]
            ids = [text(each) for each in group["molecule_id"][()]]
            if wanted in ids:
                fits.append((text(group.attrs.get("created_utc", "")), name, ids.index(wanted)))
        if not fits:
            which = f"model {names[0]}" if len(names) == 1 else "no stored model"
            verb = "did not fit" if len(names) == 1 else "fitted"
            return StoredPath(reason=f"{which} {verb} the molecule")
        _created, name, index = max(fits)
        group = f[IDEALIZATION_GROUP][name]
        if "idealized" not in group:
            return StoredPath(model_name=name, reason=f"model {name} stores no path")
        return StoredPath(path=group["idealized"][index], model_name=name)


def outcome_message(fit: ProjectFit, result: IdealizeResult) -> str:
    """Return the status line after a fit: method, state count and molecules fitted."""
    label = METHOD_LABELS.get(fit.method, fit.method)
    stored = stored_model(result)
    if fit.stale_only:
        refit = next((r for r in result.refits if r.model_name == fit.method), None)
        if stored is None or refit is None:
            return f"Idealize project: no molecule of the {fit.method} model is stale"
        return (
            f"Refitted the {fit.method} model ({label}): {stored.nstates} states, "
            f"{stored.n_molecules} molecules fitted, {refit.n_stale} of them stale"
        )
    if stored is None:
        return "Idealize project: no model was written"
    return (
        f"Idealized the project with {label}: {stored.nstates} states, "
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

    @property
    def elapsed(self) -> float:
        """The seconds since the fit started."""
        return max(0.0, self._clock() - self._started)

    @property
    def stage(self) -> str:
        """The stage in words, with the count of fits when there is one."""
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
    "rejected": "rejected (Exclude rejected is on)",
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
    selection is all of them, or those of the condition. Each is classed by the services'
    [`accepted_keys`][tether.services.idealize.accepted_keys] and
    [`rejected_keys`][tether.services.ranking_reject.rejected_keys]. A refit leaves out only
    the members that a new trace generation moved
    ([`refit_membership`][tether.project.idealize.refit_membership]). A key is counted once.
    """
    if fit.stale_only:
        refit = next((r for r in result.refits if r.model_name == fit.method), None)
        moved = 0 if refit is None else len(refit.moved_keys)
        return {"moved": moved} if moved else {}
    from tether.services.curation_finish import undecided_rules
    from tether.services.ranking_reject import rejected_keys

    stored = stored_model(result)
    fitted = set() if stored is None else set(stored.molecule_keys)
    members = (
        None
        if fit.condition is None
        else set(project.molecules_by_condition().get(fit.condition, ()))
    )
    accepted = set(accepted_keys(project))
    rejected = set(rejected_keys(project))
    left_out = undecided_rules(project)[None].left_out
    counts: dict[str, int] = {}
    for key in dict.fromkeys(keys):
        if key in fitted or (members is not None and key not in members):
            continue
        reason = (
            "rejected"
            if key in rejected
            else "accepted"
            if key in accepted
            else "left_out"
            if key in left_out
            else "undecided"
        )
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def _skipped_line(skipped: Mapping[str, int]) -> str:
    parts = [
        f"{count} {_SKIP_REASONS.get(reason, reason)}"
        for reason, count in skipped.items()
        if count > 0
    ]
    return f"Skipped: {', '.join(parts)}." if parts else "Skipped: none."


def fit_summary(fit: ProjectFit, result: IdealizeResult, skipped: Mapping[str, int]) -> str:
    """Return the summary the dialog ends with (#1971).

    It gives the molecules fitted, the model and its state count, and the molecules skipped
    and why ([`skipped_molecules`][]).
    """
    label = METHOD_LABELS.get(fit.method, fit.method)
    stored = stored_model(result)
    if fit.stale_only:
        refit = next((r for r in result.refits if r.model_name == fit.method), None)
        if stored is None or refit is None:
            return f"No molecule of the {fit.method} model was stale, so nothing was refitted."
        return (
            f"Refitted {stored.n_molecules} molecules with {label}, {refit.n_stale} of them "
            f"stale. Model {stored.model_name}: {stored.nstates} states.\n"
            f"{_skipped_line(skipped)}"
        )
    if stored is None:
        return "The fit ended without writing a model."
    how = "fixed" if stored.nstates_selected_by == "fixed" else "chosen by the largest ELBO"
    return (
        f"Fitted {stored.n_molecules} molecules with {label}. Model {stored.model_name}: "
        f"{stored.nstates} states ({how}).\n{_skipped_line(skipped)}"
    )


def kept_note(models: Sequence[str]) -> str:
    """Return what a cancelled or failed fit kept: no new model, and the models stored."""
    if not models:
        return "No model was written. The project has no idealization model."
    return f"No model was written. The project keeps its models: {', '.join(models)}."


class IdealizeProjectDialog:
    """The "Idealize project…" dialog: the choices, the running fit and its summary.

    It shows the method, the state count (automatic or fixed), the molecules (the accepted
    ones, by condition when the project holds several) and "Refit stale only". When the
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
    **Run** accepts the dialog. Closing the dialog while the fit runs leaves the fit running.
    """

    def __init__(
        self,
        facts: FitFacts,
        *,
        exclude_rejected: bool = True,
        rejected: Mapping[str | None, int] | None = None,
        undecided: Mapping[str | None, UndecidedRule] | None = None,
        sidecar_python: str | os.PathLike[str] | None = None,
        on_run: Callable[[ProjectFit], object] | None = None,
        on_show_analyze: Callable[[str | None], object] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui.about import docs_page_url

        self._facts = facts
        self._exclude_rejected = exclude_rejected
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

        self._molecules = QtWidgets.QComboBox()
        self._molecules.addItem(f"Accepted molecules ({facts.accepted.get(None, 0)})", None)
        for condition in facts.conditions:
            count = facts.accepted.get(condition, 0)
            self._molecules.addItem(f"Accepted in condition {condition} ({count})", condition)
        form.addRow("Molecules", self._molecules)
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
            "Refit the stored model of this method with the settings it stored, when a "
            "molecule of it is stale."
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
            self._located.setText(f"Using {self._sidecar}, chosen with Locate….")

        # --- the running fit, and its end (#1971) -----------------------------------------
        self._stage = QtWidgets.QLabel()
        self._stage.setObjectName("idealize-project-stage")
        self._elapsed = QtWidgets.QLabel()
        self._elapsed.setObjectName("idealize-project-elapsed")
        self._summary = QtWidgets.QLabel()
        self._summary.setWordWrap(True)
        self._summary.setObjectName("idealize-project-summary")
        self._timer = QtCore.QTimer(dialog)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.show_progress)

        buttons = QtWidgets.QDialogButtonBox()
        Role = QtWidgets.QDialogButtonBox.ButtonRole  # noqa: N806 - a Qt enum
        self._ok = buttons.addButton("Run", Role.AcceptRole)
        self._ok.setDefault(True)
        self._close = buttons.addButton("Cancel", Role.RejectRole)
        self._fit_cancel = buttons.addButton("Cancel", Role.ActionRole)
        self._fit_cancel.setObjectName("idealize-project-cancel-fit")
        self._fit_cancel.setToolTip("Stop the fit before its model is written.")
        self._analyze = buttons.addButton("Show in Analyze", Role.ActionRole)
        self._analyze.setObjectName("idealize-project-show-in-analyze")
        self._ok.clicked.connect(self._run)
        self._close.clicked.connect(dialog.reject)
        self._fit_cancel.clicked.connect(self._cancel_fit)
        self._analyze.clicked.connect(self._show_in_analyze)

        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(self._choose_page)
        layout.addWidget(self._replaces)
        layout.addWidget(self._reason)
        layout.addWidget(self._sidecar_row)
        layout.addWidget(self._located)
        layout.addWidget(self._stage)
        layout.addWidget(self._elapsed)
        layout.addWidget(self._summary)
        layout.addWidget(buttons)

        for signal in (
            self._method.currentIndexChanged,
            self._molecules.currentIndexChanged,
            self._auto.toggled,
            self._stale_only.toggled,
            self._nstates.valueChanged,
        ):
            signal.connect(self._sync)
        self._show_state()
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
        from pyqtgraph.Qt import QtWidgets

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
        return out

    def set_exclude_rejected(self, exclude: bool) -> None:
        """Follow the **Exclude rejected** box of the window while the dialog is open (#643)."""
        self._exclude_rejected = bool(exclude)
        self._rejected_note.setText(rejected_note(self._exclude_rejected))
        self._sync()

    def set_curation(
        self,
        accepted: Mapping[str | None, int],
        rejected: Mapping[str | None, int],
        undecided: Mapping[str | None, UndecidedRule],
    ) -> None:
        """Follow the curation behind the dialog: a finish, a reopen or a label edit (#1927).

        The dialog is modeless, so curation goes on behind it. Its accepted, rejected and
        kept counts, and so its scope line and whether **Run** may start, follow the
        project as the fit reads it when it starts.
        """
        self._facts = dataclasses.replace(self._facts, accepted=dict(accepted))
        self._rejected_counts = dict(rejected)
        self._undecided = dict(undecided)
        self._kept_counts = {c: len(rule.kept) for c, rule in self._undecided.items()}
        self._sync()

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
        index = self._molecules.findData(fit.condition)
        self._molecules.setCurrentIndex(max(index, 0))
        self._stale_only.setChecked(fit.stale_only)
        self._sync()

    def choice(self) -> ProjectFit:
        """Return the fit the dialog shows now."""
        stale_only = self._stale_only.isChecked()
        return ProjectFit(
            method=self._method.currentData(),
            nstates=None if stale_only or self._auto.isChecked() else self._nstates.value(),
            condition=None if stale_only else self._molecules.currentData(),
            stale_only=stale_only,
            include_rejected=not stale_only and not self._exclude_rejected,
            sidecar_python=None if self._sidecar is None else str(self._sidecar),
        )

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
        if self._dialog.windowModality() != QtCore.Qt.WindowModality.NonModal:
            # The window stays usable while the fit runs; Qt applies a new modality on show.
            shown = self._dialog.isVisible()
            self._dialog.hide()
            self._dialog.setWindowModality(QtCore.Qt.WindowModality.NonModal)
            if shown:
                self._dialog.show()
        self._fit_cancel.setEnabled(True)
        self._show_state()
        self.show_progress()
        self._timer.start()

    def show_finished(
        self, fit: ProjectFit, result: IdealizeResult, skipped: Mapping[str, int]
    ) -> None:
        """End with the summary of a fit that stored its model ([`fit_summary`][])."""
        stored = stored_model(result)
        self._written_model = None if stored is None else stored.model_name
        self._end(fit_summary(fit, result, skipped), analyze=stored is not None)

    def show_cancelled(self, models: Sequence[str]) -> None:
        """End with what a cancelled fit kept."""
        self._end(f"The fit was cancelled. {kept_note(models)}", analyze=bool(models))

    def show_failed(self, message: str, models: Sequence[str]) -> None:
        """End with why the fit failed, and what it kept."""
        self._end(f"The fit failed: {message} {kept_note(models)}", analyze=bool(models))

    def _end(self, text: str, *, analyze: bool) -> None:
        self._timer.stop()
        self._state = "done"
        self._summary.setText(text)
        self._analyze.setEnabled(analyze and self._on_show_analyze is not None)
        self._show_state()

    def _show_state(self) -> None:
        choose = self._state == "choose"
        running = self._state == "running"
        done = self._state == "done"
        for widget in (self._choose_page, self._replaces, self._reason, self._ok):
            widget.setVisible(choose)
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
        self._close.setText("Cancel" if choose else "Close")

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
        fit = self.choice()
        model = self._facts.models.get(fit.method)
        if model is not None and not stale_only:
            self._replaces.setText(f"The fit replaces the stored {fit.method} model.")
        else:
            self._replaces.setText("")
        facts = dataclasses.replace(self._facts, sidecar_problem=self._sidecar_problem)
        rule = self._undecided.get(fit.condition)
        self._scope_note.setText("" if stale_only else scope_note(rule, fit.include_rejected))
        self._scope_note.setVisible(not stale_only)
        refusal = fit_refusal(fit, facts, self._rejected_counts, self._kept_counts)
        problem = facts.sidecar_problem
        if problem is not None:
            show_refusal(
                dataclasses.replace(SIDECAR_REFUSAL, details=(problem,)),
                Place.INLINE,
                self._reason,
            )
        else:
            self._reason.setText(refusal or "")
        self._ok.setEnabled(refusal is None)
        self._show_state()


def _sidecar_problem(interpreter: Path) -> str | None:
    """Return the service's quick check of *interpreter*: why it cannot be used, or ``None``.

    It is read through the module, so a test can replace it.
    """
    from tether.services import idealize as service

    return service.sidecar_problem(str(interpreter))
