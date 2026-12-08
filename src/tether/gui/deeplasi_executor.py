# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Deep-LASI re-analysis wizard — the executor (PRD §7.8, M7).

The M7 "New project from Deep-LASI data" workflow (PRD §7.8, goal G8) reconstructs a
round-trip-ready project *without re-extraction*. [`tether.io.intake`][] discovers the
acquisitions, [`tether.gui.deeplasi_wizard`][] turns that discovery into a reviewed,
user-confirmed [`WizardPlan`][tether.gui.deeplasi_wizard.WizardPlan], and **this module runs
it**: for each runnable acquisition it calls the import of
[`tether.services.deeplasi`][], which decodes the Deep-LASI files and drives the
already-frozen importers (ADR-0100).

* [`WizardMode`][tether.gui.deeplasi_wizard.WizardMode] ``reconstruct`` →
  [`reconstruct_acquisition`][tether.services.deeplasi.reconstruct_acquisition], over
  [`tether.project.reconstruct.reconstruct_project`][] — movie *provenance* (hashed
  from the raw ``.tif``, never re-extracted), the ``.mat`` pre-integrated traces, the
  recovered donor/acceptor coordinates (``.tdat`` or ``.mat`` per the plan), the ``.tdat``
  correction factors, and the SMD-curated selection.
* ``analysis_only`` → [`import_analysis_only`][tether.services.deeplasi.import_analysis_only],
  over [`tether.project.analysis_import.import_analysis_only_project`][] — a movie-less,
  coordinate-less degraded import of the SMD or bare ``.txt``.

The plan's [`ProjectLayout`][tether.gui.deeplasi_wizard.ProjectLayout] decides where each
acquisition goes (#1668). With ``one_project``, the first reconstruction that succeeds
creates the plan's one project and each later one is appended to it through
[`append_acquisition`][tether.services.deeplasi.append_acquisition], under the project's
writer lock; an analysis-only acquisition still writes its own project. With
``per_acquisition``, each acquisition writes its own project.

Like the controller (and [`tether.gui.roundtrip`][]), the executor is **Qt-free**: it
touches only the plan dataclasses and the service, so it runs in the default test matrix
without a display. The QWizard widget ([`tether.gui.deeplasi_wizard_ui`][]) drives it
through [`execute_plan`][].

A plan's ``"tdat"`` coordinate choice is the one place the plan can degrade: the service
honours it only when the ``.tdat`` molecule count matches the export, and otherwise uses the
export-aligned ``.mat`` coordinates with a warning ([`tether.services.deeplasi`][] says why).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from tether.gui.deeplasi_wizard import WizardMode
from tether.services import deeplasi

if TYPE_CHECKING:
    from tether.gui.deeplasi_wizard import WizardPlan
    from tether.project.analysis_import import AnalysisOnlyImportSummary
    from tether.project.reconstruct import ReconstructionSummary

__all__ = [
    "ExecutedAcquisition",
    "ExecutionReport",
    "execute_plan",
]

# --------------------------------------------------------------------------- #
# the per-acquisition + whole-run result records
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ExecutedAcquisition:
    """The outcome of importing one runnable acquisition (PRD §7.8).

    Exactly one of [`reconstruct`][] / [`analysis_only`][] is set on success; on
    failure both are ``None`` and [`error`][] carries the ``"Type: message"`` reason.
    """

    #: The acquisition's grouping key (its identity in the wizard/plan).
    key: str
    #: The mode that was run (`WizardMode`).
    mode: WizardMode
    #: Where the ``.tether`` was (or would have been) written: the plan's one project for
    #: a reconstruction in the one-project layout.
    output_path: Path
    #: Whether the import succeeded.
    ok: bool
    #: For a reconstruction, which coordinate source was actually used (``"tdat"`` /
    #: ``"mat"``); ``""`` for an analysis-only import or a failure before resolution.
    coordinate_source: str = ""
    #: The reconstruction summary (reconstruct mode, success).
    reconstruct: ReconstructionSummary | None = None
    #: The analysis-only import summary (analysis-only mode, success).
    analysis_only: AnalysisOnlyImportSummary | None = None
    #: A ``"Type: message"`` reason when `ok` is ``False``; ``""`` otherwise.
    error: str = ""
    #: Non-fatal advisories raised during the import (e.g. a coordinate-source fallback).
    warnings: tuple[str, ...] = ()
    #: Whether the acquisition was appended to the one project rather than creating it.
    appended: bool = False

    @property
    def summary(self) -> ReconstructionSummary | AnalysisOnlyImportSummary | None:
        """The mode-appropriate importer summary (``None`` on failure)."""
        return self.reconstruct if self.reconstruct is not None else self.analysis_only


@dataclass(frozen=True)
class ExecutionReport:
    """The result of executing a whole [`WizardPlan`][tether.gui.deeplasi_wizard.WizardPlan]."""

    #: The directory the projects were written into.
    output_dir: Path
    #: One entry per runnable acquisition, in plan order.
    executed: tuple[ExecutedAcquisition, ...] = ()

    @property
    def succeeded(self) -> tuple[ExecutedAcquisition, ...]:
        """The acquisitions that imported successfully."""
        return tuple(e for e in self.executed if e.ok)

    @property
    def failed(self) -> tuple[ExecutedAcquisition, ...]:
        """The acquisitions that failed to import."""
        return tuple(e for e in self.executed if not e.ok)

    @property
    def n_ok(self) -> int:
        """How many acquisitions imported successfully."""
        return len(self.succeeded)

    @property
    def n_failed(self) -> int:
        """How many acquisitions failed to import."""
        return len(self.failed)

    @property
    def ok(self) -> bool:
        """Whether every runnable acquisition imported (and at least one ran)."""
        return bool(self.executed) and not self.failed

    @property
    def projects(self) -> tuple[Path, ...]:
        """The projects written, each once, in the order they were first written."""
        return tuple(dict.fromkeys(e.output_path for e in self.succeeded))


# --------------------------------------------------------------------------- #
# the public entry point
# --------------------------------------------------------------------------- #


def execute_plan(
    plan: WizardPlan,
    output_dir: str | Path,
    *,
    overwrite: bool = False,
    detect_photobleach: bool = True,
    raise_on_error: bool = False,
) -> ExecutionReport:
    """Execute a finalized [`WizardPlan`][tether.gui.deeplasi_wizard.WizardPlan] (PRD §7.8).

    Writes the runnable acquisitions into ``output_dir``, decoding their Deep-LASI files
    and driving the frozen importers through [`tether.services.deeplasi`][] without
    re-extraction (module docstring). The plan's
    [`layout`][tether.gui.deeplasi_wizard.WizardPlan.layout] decides the files: with
    ``one_project`` every reconstruction goes into ``output_dir / plan.project_name``,
    the first that succeeds creating it and each later one appended under its writer
    lock (#1668), and only while the project there still holds the movie that created it,
    so a project another writer replaced in between takes no append (#1777); otherwise,
    and for an analysis-only acquisition in either layout,
    each writes ``output_dir / output_name``. Each write is atomic (temp →
    ``os.replace``), so a failed acquisition leaves no partial output and leaves the
    one project as it was before that acquisition.

    By default the run is **fail-soft**: a failing acquisition is recorded in the report
    and the batch continues (the wizard shows per-acquisition outcomes). Pass
    ``raise_on_error=True`` to re-raise the first failure instead.

    Parameters
    ----------
    plan:
        The finalized plan (only its runnable ``acquisitions`` are executed).
    output_dir:
        The directory the ``.tether`` projects are written into (created if absent).
    overwrite:
        Passed through to each importer that creates a file; ``False`` refuses to
        clobber an existing one, the one project included. An append never replaces.
    detect_photobleach:
        Passed through to
        [`reconstruct_acquisition`][tether.services.deeplasi.reconstruct_acquisition].
    raise_on_error:
        Re-raise the first import failure instead of recording it and continuing.

    Returns
    -------
    ExecutionReport
        One [`ExecutedAcquisition`][] per runnable acquisition, plus roll-ups.

    Raises
    ------
    ValueError
        If the plan writes the one project (the one-project layout and a reconstruction)
        and names no project file, or one an acquisition that writes its own file also
        names.
    """
    out_dir = Path(output_dir)
    if any(plan.writes_into_project(a) for a in plan.acquisitions):
        name = plan.project_name.strip().casefold()
        if not name:
            raise ValueError("the one-project layout needs a project name")
        clash = [
            a.key
            for a in plan.acquisitions
            if not plan.writes_into_project(a) and a.output_name.casefold() == name
        ]
        if clash:
            raise ValueError(
                f"the one project {plan.project_name!r} has the output name of {', '.join(clash)}"
            )
    out_dir.mkdir(parents=True, exist_ok=True)

    results: list[ExecutedAcquisition] = []
    # The movie that created the one project, once one has: each later acquisition is
    # appended only to a project that still holds it (#1777).
    anchor: str | None = None
    for acq in plan.acquisitions:
        into = plan.writes_into_project(acq)
        out = out_dir / (plan.project_name if into else acq.output_name)
        append = into and anchor is not None
        try:
            if acq.mode is WizardMode.RECONSTRUCT:
                if append:
                    done = deeplasi.append_acquisition(
                        acq.fileset,
                        out,
                        coordinate_source=acq.coordinate_source,
                        categories=acq.categories,
                        detect_photobleach=detect_photobleach,
                        expected_movie_id=anchor,
                    )
                else:
                    done = deeplasi.reconstruct_acquisition(
                        acq.fileset,
                        out,
                        coordinate_source=acq.coordinate_source,
                        categories=acq.categories,
                        overwrite=overwrite,
                        detect_photobleach=detect_photobleach,
                    )
                    if into and anchor is None:
                        anchor = done.summary.movie_id
                results.append(
                    ExecutedAcquisition(
                        key=acq.key,
                        mode=acq.mode,
                        output_path=out,
                        ok=True,
                        coordinate_source=done.coordinate_source,
                        reconstruct=done.summary,
                        warnings=done.warnings,
                        appended=append,
                    )
                )
            elif acq.mode is WizardMode.ANALYSIS_ONLY:
                ao_summary = deeplasi.import_analysis_only(
                    acq.fileset, out, categories=acq.categories, overwrite=overwrite
                )
                results.append(
                    ExecutedAcquisition(
                        key=acq.key,
                        mode=acq.mode,
                        output_path=out,
                        ok=True,
                        analysis_only=ao_summary,
                    )
                )
            else:  # a finalized plan never carries a skip, but never trust that blindly
                raise ValueError(f"{acq.key!r} has non-runnable mode {acq.mode.value}")
        except Exception as exc:  # noqa: BLE001 — fail-soft: record + continue (atomic imports)
            if raise_on_error:
                raise
            results.append(
                ExecutedAcquisition(
                    key=acq.key,
                    mode=acq.mode,
                    output_path=out,
                    ok=False,
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
    return ExecutionReport(output_dir=out_dir, executed=tuple(results))
