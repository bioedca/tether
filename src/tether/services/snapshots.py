# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Export a figure of an analysis-set version, with its result snapshot (#943, PRD §7.9).

[`export_result`][] is the one function that exports a result. It draws a
[`PlotComposition`][tether.services.compositions.PlotComposition] whose series come from one
frozen version of an analysis set, writes the figure and its data tables with
[`export_figure`][tether.analysis.plot_export.export_figure], and stores a
[`ResultSnapshot`][tether.project.snapshots.ResultSnapshot] in the project that owns the set.
The files and the snapshot are written together, or not at all.

[`read_result_snapshots`][tether.project.snapshots.read_result_snapshots] lists the snapshots of
a project, and [`read_result_snapshot`][tether.project.snapshots.read_result_snapshot] gives one.

This module imports no Qt module, and it imports Matplotlib only when it runs.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.project.analysis_sets import (
    OWNER,
    AnalysisSetVersion,
    VersionSeries,
    _reference_at,
    _same_file,
)
from tether.project.core import Project
from tether.project.correction_states import Actor
from tether.project.lock import file_identity
from tether.project.snapshots import (
    ResultSnapshot,
    SnapshotSeries,
    read_drawn_fit,
    read_result_snapshot,
    read_result_snapshots,
    save_result_snapshot,
)
from tether.services.base import CommandFailed, RequestRefused
from tether.services.plots import APPARENT_E_PLOTS, compose_plot, matplotlib_defaults, plot_spec

if TYPE_CHECKING:
    from os import PathLike

    from tether.analysis.plot_export import PlotExportResult
    from tether.services.compositions import PlotComposition
    from tether.services.plots import PlotOutcome

__all__ = [
    "ExportedResult",
    "export_result",
    "read_result_snapshot",
    "read_result_snapshots",
]


@dataclass(frozen=True)
class ExportedResult:
    """What [`export_result`][] wrote: the files and the snapshot, and what it drew."""

    files: PlotExportResult
    snapshot: ResultSnapshot
    outcome: PlotOutcome


def _version_of(project: Project, composition: PlotComposition) -> AnalysisSetVersion:
    """Return the one version that each series of ``composition`` is from, or refuse."""
    found: dict[tuple[str, str], AnalysisSetVersion] = {}
    for series in composition.series:
        selection = series.selection
        version = selection.version if isinstance(selection, VersionSeries) else selection
        if not isinstance(version, AnalysisSetVersion):
            raise RequestRefused(
                f"the series {series.label!r} is not from a frozen version of an analysis set, "
                "so a result snapshot cannot say what it was made from; freeze an analysis set "
                "and draw that version"
            )
        found[version.instance, version.sha256] = version
    if len(found) != 1:
        raise RequestRefused(
            "a result is made from one version of one analysis set, and this composition has "
            f"{len(found)}"
        )
    (version,) = found.values()
    if not _same_file(version.owner_path, project.path):
        raise RequestRefused(
            f"the analysis set {version.definition.name!r} is stored in "
            f"{version.owner_path.name}, not in {project.path.name}"
        )
    return version


def _file_state(path: Path) -> tuple[Any, ...] | None:
    """Return what a write to the file changes, or ``None`` when there is no file."""
    try:
        stat = path.stat()
    except OSError:  # compose_plot says why the project cannot be read
        return None
    return stat.st_mtime_ns, stat.st_size, file_identity(path)


def _recipe(composition: PlotComposition, ref: str) -> dict[str, Any]:
    """Return what to draw, with no path: the project is named by its reference."""
    return {
        "plot": composition.plot,
        "project": ref,
        "series": [
            {
                "label": s.label,
                # The series of the version, or ``None`` for the whole version.
                "of": s.selection.label if isinstance(s.selection, VersionSeries) else None,
                "include_stale": s.include_stale,
                "color": s.color,
                # Only when each series has its own (#2225): the fit is in the snapshot's fits.
                **(
                    {}
                    if s.model is None
                    else {"model": {"name": s.model.name, "states": dict(s.model.states)}}
                ),
            }
            for s in composition.series
        ],
        "model_name": composition.model_name if plot_spec(composition.plot).needs_model else None,
        "states": dict(composition.states),
        "efficiency": composition.efficiency,
        "settings": dict(composition.settings),
    }


def export_result(
    project: Project,
    composition: PlotComposition,
    out_stem: str | PathLike[str],
    actor: Actor,
    *,
    formats: tuple[str, ...] | None = None,
    dpi: int | None = None,
    overwrite: bool = True,
    created_utc: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> ExportedResult:
    """Export ``composition`` to files at ``out_stem``, and store its result snapshot.

    ``project`` owns the analysis set and gets the snapshot. ``composition.project_path`` is
    the project that is drawn: the owner, or a linked project of the set. The movies' verified
    frame times come from the version. ``formats``, ``dpi`` and ``created_utc`` are those of
    [`export_figure`][tether.analysis.plot_export.export_figure]. The data tables are always
    written. Files with the same names are replaced, and they are put back when the snapshot
    cannot be stored. Without ``overwrite``, such a file is refused.

    Raises
    ------
    RequestRefused
        A series is not from a version of an analysis set, the series are from two versions,
        ``project`` does not own the set, the drawn project is not in the version, or the
        composition draws another E than the set is analyzed in. A plot that draws only
        apparent E is refused for a set in corrected E. Nothing is written.
    CommandFailed
        The plot cannot be drawn, for example because the data changed since the freeze, or
        the drawn project changed while the figure was drawn. Nothing is written.
    FileExistsError
        Without ``overwrite``, a file with one of the names exists. Nothing is written.
    TimeoutError
        Another export to the same names did not end in time. Nothing is written.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    from tether.analysis.plot_export import (  # noqa: PLC0415
        DEFAULT_EXPORT_DPI,
        DEFAULT_PLOT_FORMATS,
        export_figure,
    )
    from tether.services.exports import (  # noqa: PLC0415, PLC2701
        _destination_guard,
        _drop,
        _place,
        _refuse_existing,
        _undo,
    )

    version = _version_of(project, composition)
    drawn = Path(composition.project_path)
    ref = OWNER if _same_file(drawn, project.path) else _reference_at(project.path, drawn)
    if ref not in version.projects:
        raise RequestRefused(f"{drawn.name} is not a project of the analysis-set version")
    spec = plot_spec(composition.plot)
    mode = version.definition.mode.value
    if composition.plot in APPARENT_E_PLOTS and composition.efficiency != mode:
        raise RequestRefused(
            f"the analysis set {version.definition.name!r} is analyzed in {mode} E, and the "
            f"composition draws {composition.efficiency} E"
        )

    def fits() -> list[Any]:
        names = [s.model.name for s in composition.series if s.model is not None]
        if composition.model_name is not None:
            names = [composition.model_name]
        if not spec.needs_model:
            return []
        try:
            return [read_drawn_fit(drawn, name, project=ref) for name in dict.fromkeys(names)]
        except KeyError:  # compose_plot names the models that the project has
            return []

    drawn_fits, state = fits(), _file_state(drawn)
    outcome = compose_plot(
        drawn,
        composition.plot,
        composition.series,
        model_name=composition.model_name,
        states=dict(composition.states),
        frame_times={
            m.movie_id: m.frame_time if m.frame_time_verified else None
            for m in version.movies
            if m.project == ref
        },
        efficiency=composition.efficiency,
        settings=dict(composition.settings),
        # The provenance file records it. The recipe does not: a frozen version holds no
        # rejected molecule, so the choice changes nothing of what is drawn.
        include_rejected=composition.include_rejected,
    )
    if outcome.figure is None:
        raise CommandFailed(outcome.missing)
    # The lock of the owner does not stop a writer of a linked project. The file state shows a
    # change that was undone, and the content one that the file system does not show yet.
    try:
        version.molecule_keys_in(Project.open(drawn))
        changed = fits() != drawn_fits or _file_state(drawn) != state
    except (OSError, ValueError):
        changed = True
    if changed:
        raise CommandFailed(f"{drawn.name} changed while the figure was drawn; export it again")

    stem = Path(out_stem)
    created = created_utc or datetime.now(UTC).isoformat()
    with (
        matplotlib_defaults(),
        tempfile.TemporaryDirectory(dir=stem.parent, prefix=".tether-export-") as folder,
    ):
        staged = export_figure(
            outcome.figure,
            Path(folder) / stem.name,
            tether_export=f"plot:{composition.plot}",
            source=drawn.name,
            parameters={
                **outcome.export_parameters(),
                "selection": {
                    "analysis_set": version.set_id,
                    "name": version.definition.name,
                    "version": version.version,
                    "sha256": version.sha256,
                },
            },
            formats=DEFAULT_PLOT_FORMATS if formats is None else formats,
            dpi=DEFAULT_EXPORT_DPI if dpi is None else dpi,
            created_utc=created,
            data_csv=True,
        )
        files = replace(
            staged,
            stem=stem,
            paths={k: stem.with_name(p.name) for k, p in staged.paths.items()},
            data_paths={k: stem.with_name(p.name) for k, p in staged.data_paths.items()},
            provenance_path=stem.with_name(staged.provenance_path.name),
        )
        written = [*staged.paths.values(), *staged.data_paths.values(), staged.provenance_path]
        # One export at a time uses these names, until its snapshot is stored or its files are
        # put back: a snapshot never describes the files of another export.
        with _destination_guard(stem):
            targets = [stem.with_name(p.name) for p in written]
            if not overwrite:
                _refuse_existing(targets)
            kept, placed = _place(list(zip(written, targets, strict=True)), staged.stem)
            try:
                snapshot = save_result_snapshot(
                    project,
                    version,
                    actor,
                    fits=drawn_fits,
                    recipe=_recipe(composition, ref),
                    settings=outcome.settings,
                    series=[SnapshotSeries(m.label, m.molecule_ids) for m in outcome.molecules],
                    tables=files.data_paths,
                    figures=files.paths,
                    provenance=files.provenance_path,
                    # The full default text, also when the figure hides it (PRD §7.9).
                    footer=outcome.footer,
                    created_utc=created,
                    write_guard=write_guard,
                )
            except BaseException:
                _undo(kept, placed)
                raise
            _drop(kept)
    return ExportedResult(files, snapshot, outcome)
