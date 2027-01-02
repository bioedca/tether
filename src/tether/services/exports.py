# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The three project exports of the application's **File → Export** menu (#621, PRD §7.9).

A front end builds an [`ExportRequest`][] and runs [`run_export`][] on a worker thread. It
calls one existing function of [`tether.project.export`][] and adds no export logic:

* ``table`` calls [`export_molecule_table_csv`][tether.project.export.export_molecule_table_csv];
* ``traces`` calls [`export_deeplasi_txt`][tether.project.export.export_deeplasi_txt];
* ``subset`` calls [`export_subset_tether`][tether.project.export.export_subset_tether].

[`run_export`][] writes the export and its provenance file under a temporary name in the
destination's folder, then moves both into place. So a cancel asked while the function runs
writes nothing, and the files are the ones the function writes for the same arguments.
[`export_message`][] is the status line of a finished export, in the form ``tether export``
prints, and [`error_text`][] the message of a failed one, unchanged from the function.

Like [`tether.services.movies`][], this is not a registered service command: ``tether
export`` is the command-line route to the same functions. ``plot`` below is one.

**Figures** (#377, FR-PLOT). [`export_plot`][] exports the figure of a
[`PlotOutcome`][tether.services.plots.PlotOutcome] with
[`export_figure`][tether.analysis.plot_export.export_figure]: **Export figure…** of the Analyze
section calls it. It writes the three figure files and the provenance file, all of them or none.

**A saved composition** (#659, FR-PLOT). The service command ``plot`` ([`PlotRequest`][],
[`run_plot`][]) reads a composition file, draws it with
[`compose_plot`][tether.services.plots.compose_plot] under the rules of the Analyze section, and
exports it with [`export_plot`][], so a file has the figure and the provenance that the
application gives it. It can draw the composition for another project, and over a frozen version
of an analysis set. A figure of a version goes through
[`export_result`][tether.services.snapshots.export_result], which stores a result snapshot. No
Qt module is imported.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from contextlib import AbstractContextManager

    from matplotlib.figure import Figure

    from tether.analysis.plot_export import PlotExportResult
    from tether.project.analysis_sets import AnalysisSetVersion
    from tether.project.correction_states import Actor
    from tether.project.export import ExportResult
    from tether.project.snapshots import ResultSnapshot
    from tether.services.compositions import PlotComposition
    from tether.services.plots import PlotOutcome

__all__ = [
    "DEFAULT_CURATOR_ALIAS",
    "ExportKind",
    "ExportRequest",
    "PlotRequest",
    "PlotResult",
    "default_destination",
    "error_text",
    "export_message",
    "export_plot",
    "figure_data_files",
    "figure_files",
    "figure_stem",
    "files_left_behind",
    "include_rejected_default",
    "left_behind_text",
    "run_export",
    "run_plot",
    "with_suffix",
]


class ExportKind(StrEnum):
    """The three project exports of the **File → Export** menu."""

    TABLE = "table"
    TRACES = "traces"
    SUBSET = "subset"


_SUFFIX: dict[ExportKind, str] = {
    ExportKind.TABLE: ".csv",
    ExportKind.TRACES: ".txt",
    ExportKind.SUBSET: ".tether",
}

#: The ``include_rejected`` default of each function: the table is a full inventory.
INCLUDE_REJECTED: dict[ExportKind, bool] = {
    ExportKind.TABLE: True,
    ExportKind.TRACES: False,
    ExportKind.SUBSET: False,
}

#: The default prefix of "Replace curator names", as in the how-to guide (#620).
DEFAULT_CURATOR_ALIAS = "curator"


@dataclass(frozen=True)
class ExportRequest:
    """The arguments of one export, as the dialog chose them.

    ``movie_of`` is the selected molecule as ``(row, molecule_key)``, its ``/molecules`` row
    and the key the window shows for it: when set, the Deep-LASI export takes the molecules
    of that row's movie, as ``molecule_keys``. The row names the movie, since a
    ``molecule_key`` is not unique (§7.10). ``curator_alias`` is the subset's
    ``curator_alias`` (``None`` keeps the names).
    """

    kind: ExportKind
    out_path: Path
    include_rejected: bool
    include_raw: bool = False
    curator_alias: str | None = None
    movie_of: tuple[int, str] | None = None


def default_destination(kind: ExportKind, project_path: str | os.PathLike[str]) -> Path:
    """Return the destination the dialog proposes: beside the project, named after it.

    The trace file takes the ``-donc-accc-w.txt`` ending that Deep-LASI reads. The path is
    absolute, so the dialog shows the folder it writes to.
    """
    project = Path(project_path).absolute()
    names = {
        ExportKind.TABLE: f"{project.stem}.csv",
        ExportKind.TRACES: f"{project.stem}-donc-accc-w.txt",
        ExportKind.SUBSET: f"{project.stem}-subset.tether",
    }
    return project.with_name(names[kind])


def with_suffix(kind: ExportKind, text: str) -> Path:
    """Return the path ``text``, with the file ending of ``kind`` added when it has none."""
    path = Path(text)
    suffix = _SUFFIX[kind]
    return path if path.name.lower().endswith(suffix) else path.with_name(path.name + suffix)


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _movie_keys(project_path: Path, row: int, molecule_key: str) -> list[str]:
    """Return the ``molecule_key`` of each molecule of the movie of ``/molecules`` row ``row``.

    The export function selects by ``molecule_key``, which is not unique (§7.10): a key
    the movie shares with a molecule of another movie would bring that molecule in too.
    Such a movie is refused rather than exported with another movie's rows.

    Raises
    ------
    ValueError
        If ``row`` is not the molecule ``molecule_key`` (the project changed), or a key of
        the movie also names a molecule of another movie.
    """
    from tether.imaging.extract import read_molecules

    molecules = read_molecules(project_path)
    keys = [_text(k) for k in molecules["molecule_key"]]
    movies = [_text(m) for m in molecules["movie_id"]]
    if not 0 <= row < len(keys) or keys[row] != molecule_key:
        raise ValueError(
            f"the selected molecule {molecule_key!r} is not row {row} of the project; "
            "open the project again"
        )
    movie = movies[row]
    chosen = [k for k, m in zip(keys, movies, strict=True) if m == movie]
    elsewhere = {k for k, m in zip(keys, movies, strict=True) if m != movie}
    shared = sorted(set(chosen) & elsewhere)
    if shared:
        raise ValueError(
            f"molecule_key(s) {shared} of movie {movie!r} also name molecules of another "
            "movie, so the trace file cannot hold this movie alone"
        )
    return chosen


def _call(request: ExportRequest, project_path: Path, out_path: Path) -> ExportResult:
    from tether.project.export import (
        export_deeplasi_txt,
        export_molecule_table_csv,
        export_subset_tether,
    )

    if request.kind is ExportKind.TABLE:
        return export_molecule_table_csv(
            project_path, out_path, include_rejected=request.include_rejected
        )
    if request.kind is ExportKind.TRACES:
        keys = None if request.movie_of is None else _movie_keys(project_path, *request.movie_of)
        return export_deeplasi_txt(
            project_path,
            out_path,
            molecule_keys=keys,
            include_rejected=request.include_rejected,
        )
    return export_subset_tether(
        project_path,
        out_path,
        include_rejected=request.include_rejected,
        include_raw=request.include_raw,
        overwrite=True,  # the staged name exists; the destination is replaced only at the end
        curator_alias=request.curator_alias,
    )


def run_export(
    project_path: str | os.PathLike[str],
    request: ExportRequest,
    *,
    cancel: Any = None,
) -> ExportResult:
    """Write the export ``request`` of ``project_path``; the work of the background task.

    The function writes to a temporary name in the destination's folder, so a relative path
    the subset stores still names the same file. When ``cancel`` was asked for by the time
    the function returns, both files are removed and the token's ``raise_if_cancelled()``
    raises: a cancelled export writes nothing. A table or trace export checks ``cancel``
    again once it holds its destination's publish guard, so a cancel asked while it waited
    for another export to the same destination writes nothing either. Otherwise the export
    and its provenance file replace the destination's; a cancel asked after that is too
    late, and the export finishes as usual.

    Raises
    ------
    LockedError
        For a subset, when another writer holds the destination project
        ([`publish_lock`][tether.project.lock.publish_lock]).
    TimeoutError
        For a table or trace export, when another export kept publishing to the same
        destination for longer than the guard waits (`_destination_guard`); the
        destination pair is then left as that export publishes it.
    ValueError, KeyError, FileExistsError, OSError
        As the export function raises them, and ``ValueError`` when the destination is the
        project itself
        ([`refuse_source_destination`][tether.project.export.refuse_source_destination]).
    Exception
        What ``cancel.raise_if_cancelled()`` raises, when ``cancel`` was asked for. ``cancel``
        is a token with ``raise_if_cancelled()``, such as the window's background-task token.
    """
    from tether.project.export import ExportResult, refuse_source_destination

    project = Path(project_path)
    out_path = Path(request.out_path)
    what = "subset out_path" if request.kind is ExportKind.SUBSET else "export destination"
    refuse_source_destination(project, out_path, what=what)
    if cancel is not None:
        cancel.raise_if_cancelled()
    fd, name = tempfile.mkstemp(
        dir=out_path.parent, prefix=f".{out_path.name}.", suffix=f".export{out_path.suffix}"
    )
    os.close(fd)
    staged = Path(name)
    staged_provenance = staged.with_name(staged.name + ".provenance.json")
    provenance = out_path.with_name(out_path.name + ".provenance.json")
    try:
        result = _call(request, project, staged)
        if cancel is not None:
            cancel.raise_if_cancelled()
        moves = [(staged, out_path), (staged_provenance, provenance)]
        if request.kind is ExportKind.SUBSET:
            # The destination is a project: another writer may hold it (ADR-0112).
            from tether.project.lock import LockError, publish_lock, read_lock

            with publish_lock(out_path) as guard:
                current = read_lock(out_path)
                if current is None:
                    raise LockError(f"{out_path} lock ownership changed before publish")
                _publish(moves, staged, guard=guard, held=current)
        else:
            # Nothing else holds a table or trace destination: serialize its pair (#1490).
            with _destination_guard(out_path):
                if cancel is not None:  # a cancel asked while the export waited
                    cancel.raise_if_cancelled()
                _publish(moves, staged)
    except BaseException:
        for leftover in (staged, staged_provenance):
            with contextlib.suppress(FileNotFoundError):
                leftover.unlink()
        raise
    return ExportResult(path=out_path, provenance_path=provenance, n_molecules=result.n_molecules)


def _destination_guard(out_path: Path) -> AbstractContextManager[None]:
    """Return the guard that serializes publishing onto ``out_path`` and its provenance.

    One export at a time sets the destination pair aside, moves both staged files in and,
    on a failure, puts the pair back, so two exports to one destination never leave one's
    data beside the other's provenance (#1490). The guard is the operating-system file
    lock of the project lock's lifecycle guard, so it holds across threads and processes:
    a hidden ``.<name>.publish.guard`` file beside the destination, kept once created. A
    second export waits for the first; it is refused with ``TimeoutError`` when the wait
    exceeds the guard's bound. The publish is renames only, the slow write having happened
    before, so the wait is short.
    """
    from tether.project.lock import _lifecycle_guard  # noqa: PLC0415, PLC2701

    return _lifecycle_guard(out_path.with_name(f".{out_path.name}.publish"))


def _publish(
    moves: list[tuple[Path, Path]],
    staged: Path,
    *,
    guard: Callable[[], None] | None = None,
    held: Any = None,
) -> None:
    """Move each staged file onto its destination, all of them or none.

    The files already at the destinations are set aside first, under names beside the
    staged file. When a move fails, the files moved so far are removed and the previous
    ones are put back, so a failed export leaves the destination pair as it was: never new
    data with stale provenance, and never a lost previous export.

    ``guard`` is the check of the destination project's
    [`publish_lock`][tether.project.lock.publish_lock], ``held`` its lock record, and the
    first move is then that project. The moves run inside the lock's lifecycle guard
    ([`holding`][tether.project.lock.holding]), which every acquire, steal, refresh and
    release takes too, so no takeover lands between the ownership check and a move or a
    put-back. They are renames only: the slow write happened before. The project's identity
    record ([`replacement_identity`][tether.project.lock.replacement_identity]) is written
    outside that guard, as a claim takes the identity guard before the lifecycle guard; the
    two are never held at once. The project file is never set aside. The other files are
    placed first, then ``guard`` runs immediately before one atomic replace of the project.
    When the check or the replace fails, the other files are put back while the lock is
    still held. Once the project is replaced, the new pair stands whatever fails after it.
    """
    if guard is None:
        kept, placed = _place(moves, staged)
        _drop(kept)
        return
    from tether.project.lock import holding, replacement_identity

    (source, target), others = moves[0], moves[1:]
    kept: list[tuple[Path, Path]] = []
    replaced = False
    try:
        with replacement_identity(source, target), holding(target, held):
            guard()
            kept, placed = _place(others, staged)
            try:
                guard()
                os.replace(source, target)
                replaced = True
            except BaseException:
                if _still_held(guard):
                    _undo(kept, placed)
                raise
    except BaseException:
        if replaced:  # the new project and its provenance are both in place
            _drop(kept)
        raise
    _drop(kept)


def _still_held(guard: Callable[[], None]) -> bool:
    """Return whether the lock check ``guard`` still passes."""
    try:
        guard()
    except Exception:  # noqa: BLE001 - any failed check means the lock is not ours
        return False
    return True


def _place(
    moves: list[tuple[Path, Path]], staged: Path
) -> tuple[list[tuple[Path, Path]], list[Path]]:
    """Set the destination files aside and move the staged ones in; undo on a failure."""
    kept: list[tuple[Path, Path]] = []
    placed: list[Path] = []
    try:
        for i, (_source, target) in enumerate(moves):
            if target.is_file():
                aside = staged.with_name(f"{staged.name}.previous-{i}")
                os.replace(target, aside)
                kept.append((aside, target))
        for source, target in moves:
            os.replace(source, target)
            placed.append(target)
    except BaseException:
        _undo(kept, placed)
        raise
    return kept, placed


def _undo(kept: list[tuple[Path, Path]], placed: list[Path]) -> None:
    """Remove the files placed and put the ones set aside back."""
    for target in placed:
        with contextlib.suppress(FileNotFoundError):
            target.unlink()
    for aside, target in kept:
        os.replace(aside, target)


def _refuse_existing(targets: Iterable[Path]) -> None:
    """Raise ``FileExistsError`` when one of ``targets`` exists, and name them all."""
    taken = [target.name for target in targets if os.path.lexists(target)]
    if taken:
        raise FileExistsError(
            f"{', '.join(taken)} exists; give another name, or --force to replace it"
        )


def _drop(kept: list[tuple[Path, Path]]) -> None:
    """Delete the files set aside, once every move succeeded."""
    for aside, _target in kept:
        with contextlib.suppress(FileNotFoundError):
            aside.unlink()


def export_message(result: ExportResult) -> str:
    """Return the status line of a finished export, in the form ``tether export`` prints."""
    return f"Exported {result.n_molecules} molecule(s) -> {result.path.name}"


#: The endings of the files of a figure export: the formats of
#: [`DEFAULT_PLOT_FORMATS`][tether.analysis.plot_export.DEFAULT_PLOT_FORMATS], then the
#: provenance file. A test compares the two.
_FIGURE_ENDINGS = (".pdf", ".svg", ".png", ".provenance.json")


def figure_stem(text: str | os.PathLike[str]) -> Path:
    """Return the path ``text`` without the ending of a figure export's file, if it has one.

    A save dialog can add an ending to the name, and each file adds its own to the stem. Any
    other ending stays, so ``figure.v2`` is a stem.
    """
    path = Path(text)
    for ending in _FIGURE_ENDINGS:
        if path.name.lower().endswith(ending) and len(path.name) > len(ending):
            return path.with_name(path.name[: -len(ending)])
    return path


def figure_files(out_stem: str | os.PathLike[str]) -> tuple[Path, ...]:
    """Return the files that [`export_plot`][] writes at ``out_stem``."""
    stem = Path(out_stem)
    return tuple(stem.with_name(stem.name + ending) for ending in _FIGURE_ENDINGS)


def figure_data_files(outcome: PlotOutcome, out_stem: str | os.PathLike[str]) -> tuple[Path, ...]:
    """Return the CSV files that [`export_plot`][] adds at ``out_stem`` with ``data_csv``.

    The plot decides which tables there are: ``<stem>.csv``, and ``<stem>.<name>.csv`` for each
    further one. An ``outcome`` with no figure has none. Nothing is written.
    """
    from tether.analysis.plot_data import data_tables, table_path
    from tether.analysis.plot_export import _PLOTTED_ATTR

    if outcome.figure is None:
        return ()
    tables = data_tables(getattr(outcome.figure, _PLOTTED_ATTR))
    return tuple(table_path(Path(out_stem), table.name) for table in tables)


def files_left_behind(
    out_stem: str | os.PathLike[str], written: Iterable[Path]
) -> tuple[Path, ...]:
    """Return the files of an earlier export at ``out_stem`` that are not in ``written``.

    An export to a name that is in use replaces the provenance file, and only the files that it
    writes itself. A figure in another format and a data table of the earlier figure stay beside
    a provenance file that does not describe them. A CSV file counts only when its header names
    that provenance file, so a file of your own does not. Call it after an export with the files
    it wrote, or before one with the files it will write. Nothing is changed or deleted.
    """
    stem, names = Path(out_stem), {path.name for path in written}
    *figures, provenance = figure_files(stem)
    left = [path for path in figures if path.name not in names and path.is_file()]
    with contextlib.suppress(OSError):  # a folder that cannot be listed: the figures only
        left += sorted(
            path
            for path in stem.absolute().parent.iterdir()
            if path.name not in names
            and _is_data_table(path.name, stem.name)
            and _names_provenance(path, provenance)
        )
    return tuple(left)


def _names_provenance(table: Path, provenance: Path) -> bool:
    """Whether the header of the data table ``table`` names the file ``provenance``."""
    key = "# provenance: "
    try:
        with table.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if not line.startswith("#"):
                    break
                if line.startswith(key):
                    named = table.with_name(line.removeprefix(key).rstrip("\r\n"))
                    return os.path.samefile(named, provenance)
    except (OSError, ValueError):  # not readable, or the header names no file
        pass
    return False


def left_behind_text(out_stem: str | os.PathLike[str], left: Iterable[Path]) -> str:
    """Return the warning for the files of [`files_left_behind`][], or ``""`` for none."""
    names = ", ".join(path.name for path in left)
    if not names:
        return ""
    return (
        f"Not replaced: {names}. {figure_files(out_stem)[-1].name} describes only the new "
        "figure, not these files. To keep the files of each figure together, give each figure "
        "its own name."
    )


#: The height that the layout leaves free for the stamp of ``export_figure``: one line of
#: 6-point text at 0.5 % of the figure's height, in points.
_STAMP_POINTS = 10


def _leave_room_for_the_stamp(figure: Figure) -> None:
    """Keep the bottom line of ``figure`` free, so that the stamp covers no axis label.

    A plot's id makes the stamp longer than the short kinds of a script, so it can reach the
    label in the middle. A figure with a label of its own at the bottom is left as it is.
    """
    from matplotlib.layout_engine import ConstrainedLayoutEngine

    engine = figure.get_layout_engine()
    if isinstance(engine, ConstrainedLayoutEngine) and not figure.get_supxlabel():
        room = _STAMP_POINTS / 72 / figure.get_figheight()
        engine.set(rect=(0, room, 1, 1 - room))


def export_plot(
    project_path: str | os.PathLike[str],
    outcome: PlotOutcome,
    out_stem: str | os.PathLike[str],
    *,
    formats: tuple[str, ...] | None = None,
    data_csv: bool = False,
    overwrite: bool = True,
    created_utc: str | None = None,
) -> PlotExportResult:
    """Write the figure of ``outcome``, drawn from ``project_path``, to files at ``out_stem``.

    ``outcome`` is what [`compose_plot`][tether.services.plots.compose_plot] returned.
    [`export_figure`][tether.analysis.plot_export.export_figure] writes ``<stem>.pdf``,
    ``<stem>.svg``, ``<stem>.png`` and ``<stem>.provenance.json`` with the parameters of the
    outcome ([`export_parameters`][tether.services.plots.PlotOutcome.export_parameters]): for
    each series, its stale-fit choice and its frame time with the source. The project is named
    by its file name only, and it is not read. ``export_figure`` draws its stamp on a figure that
    shows no footer, so export each outcome once. With a fixed ``created_utc``, an equal outcome
    gives the same files again. ``formats`` names the figure files to write, all three by
    default, and ``data_csv`` also writes the numbers behind the figure, both as
    ``export_figure`` takes them.

    The files are written to a temporary folder beside the destination and then moved into
    place, so a failed export leaves the earlier files as they were. Files with the same names
    are replaced: ask first ([`figure_files`][], and [`figure_data_files`][] with ``data_csv``),
    or pass ``overwrite=False``. Another file of an earlier export stays, and the provenance file
    does not describe it: [`files_left_behind`][] names such files.

    Raises
    ------
    ValueError
        When ``outcome`` holds no figure; the message is the reason that it gives.
    FileExistsError
        Without ``overwrite``, when a file with one of the names exists. Nothing is written.
    TimeoutError
        When another export kept publishing to the same destination for too long.
    OSError
        When the folder or a file cannot be written.
    """
    from tether.analysis.plot_export import DEFAULT_PLOT_FORMATS, export_figure
    from tether.services.plots import matplotlib_defaults

    if outcome.figure is None:
        raise ValueError(outcome.missing)
    stem = Path(out_stem)
    _leave_room_for_the_stamp(outcome.figure)
    with (
        matplotlib_defaults(),
        tempfile.TemporaryDirectory(dir=stem.parent, prefix=".tether-export-") as name,
    ):
        folder = Path(name)
        staged = export_figure(
            outcome.figure,
            folder / stem.name,
            tether_export=f"plot:{outcome.plot_id}",
            source=Path(project_path).name,
            parameters=outcome.export_parameters(),
            formats=DEFAULT_PLOT_FORMATS if formats is None else formats,
            created_utc=created_utc,
            data_csv=data_csv,
        )
        written = [*staged.paths.values(), *staged.data_paths.values(), staged.provenance_path]
        moves = [(path, stem.with_name(path.name)) for path in written]
        with _destination_guard(stem):
            if not overwrite:
                _refuse_existing(target for _source, target in moves)
            kept, _placed = _place(moves, folder)
        _drop(kept)
    return replace(
        staged,
        stem=stem,
        paths={fmt: stem.with_name(path.name) for fmt, path in staged.paths.items()},
        data_paths={name: stem.with_name(path.name) for name, path in staged.data_paths.items()},
        provenance_path=stem.with_name(staged.provenance_path.name),
    )


def error_text(error: BaseException | None) -> str:
    """Return the message of a failed export, as the function raised it.

    ``str()`` of a ``KeyError`` quotes its message; its argument is the message itself.
    """
    if isinstance(error, KeyError) and len(error.args) == 1:
        return str(error.args[0])
    return str(error)


def include_rejected_default(kind: ExportKind) -> bool:
    """Return the ``include_rejected`` default of the function of ``kind``."""
    return INCLUDE_REJECTED[kind]


# --- plot: a saved composition to files (#659) -----------------------------------------


@dataclass(frozen=True, kw_only=True)
class PlotRequest(Request):
    """Draw the composition file ``composition`` and write the figure to ``output``.

    ``output`` ends in ``.pdf``, ``.svg`` or ``.png``, or it is a stem and ``formats`` names one
    or more of them. ``project`` is the project to draw in place of the one that the composition
    names. Each series then takes its filter to that project ([`run_plot`][]). ``data_csv`` also
    writes the numbers behind the figure. Files that exist are replaced only with ``overwrite``.

    ``analysis_set`` is the name or the id of an analysis set of the drawn project: the series
    are then those of its frozen version ``set_version`` (``None`` for the latest). The project
    gets a result snapshot, saved by ``by`` (``None`` for the login name) or under ``policy``,
    the rule of a recipe step.
    """

    COMMAND: ClassVar[str] = "plot"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("composition", "output", "project")
    PROJECT_FIELD: ClassVar[str | None] = "project"

    composition: str
    output: str
    project: str | None = None
    formats: tuple[str, ...] = ()
    data_csv: bool = False
    analysis_set: str | None = None
    set_version: int | None = None
    by: str | None = None
    policy: str | None = None
    overwrite: bool = False

    def writes_project(self) -> bool:
        """Whether the project gets a result snapshot: only with ``analysis_set``."""
        return self.analysis_set is not None


@dataclass(frozen=True)
class PlotResult:
    """The outcome of ``plot``: the files, and what was drawn.

    ``composition`` is what was drawn, over the project that was drawn. ``rules`` says, by
    series label, what a finished curation did with the undecided molecules (#1927).
    ``snapshot`` is the result snapshot of a figure of an analysis-set version. ``left_behind``
    names the files of an earlier export that stay beside the new ones ([`files_left_behind`][]).
    ``refit`` says that the drawn project holds another fit of the model than the composition was
    saved with, in the words of
    [`OpenCompositionResult.refit`][tether.services.compositions.OpenCompositionResult]. It is
    ``None`` when the project is not the one of the composition.
    """

    files: PlotExportResult
    composition: PlotComposition
    outcome: PlotOutcome
    rules: dict[str, str]
    snapshot: ResultSnapshot | None = None
    left_behind: tuple[Path, ...] = ()
    refit: str | None = None


def _figure_output(request: PlotRequest) -> tuple[Path, tuple[str, ...]]:
    """Return the stem and the formats of the files, or refuse."""
    known = tuple(ending[1:] for ending in _FIGURE_ENDINGS[:-1])
    path = Path(request.output)
    unknown = sorted(set(request.formats) - set(known))
    if unknown:
        raise RequestRefused(f"the format is one of {', '.join(known)}, not {', '.join(unknown)}")
    if path.is_dir():
        raise RequestRefused(f"{request.output} is a folder: give the name of the figure file")
    if not path.parent.is_dir():
        raise RequestRefused(f"the folder {path.parent} does not exist")
    named = path.suffix[1:].lower()
    if named in known:
        if set(request.formats) - {named}:
            raise RequestRefused(
                f"{path.name} is a {named.upper()} file, and the formats name another: give the "
                "name without its ending"
            )
        return path.with_suffix(""), (named,)
    if not request.formats:
        raise RequestRefused(
            f"{path.name} does not name a format: end it in .pdf, .svg or .png, or give --format"
        )
    return path, tuple(fmt for fmt in known if fmt in request.formats)


def _is_data_table(name: str, stem: str) -> bool:
    """Whether a data table of the figure ``stem`` can have the file name ``name``.

    The case does not count, because the file system can ignore it.
    """
    name, stem = name.casefold(), stem.casefold()
    return name.startswith(f"{stem}.") and name.endswith(".csv")


def _in_project(composition: PlotComposition, project: Path) -> PlotComposition:
    """Return ``composition`` over ``project``: each series is its filter, run there now.

    A selection names the molecules of one project, so the frozen molecules cannot be drawn in
    another one. A series with no filter, such as a part of a plot, is refused.
    """
    from tether.analysis.saved_selection import SavedSelection, SelectionFilter

    series = []
    for entry in composition.series:
        chosen = entry.selection
        if chosen is not None:
            if chosen.filter == SelectionFilter():
                raise RequestRefused(
                    f"the series {entry.label!r} is a list of molecules of "
                    f"{Path(chosen.project_path).name}, with no filter that selects them in "
                    f"{project.name}"
                )
            keys = chosen.filter.run(project)
            if not keys:
                raise CommandFailed(
                    f"{project.name} has no molecule for the series {entry.label!r}"
                    + (" ({} {!r})".format(*chosen.filter.group) if chosen.filter.group else "")
                )
            entry = replace(  # noqa: PLW2901 - the same series, over the other project
                entry, selection=SavedSelection(chosen.name, str(project), keys, chosen.filter)
            )
        series.append(entry)
    return replace(composition, project_path=str(project), series=tuple(series))


def _set_version(project: Path, name: str, number: int | None) -> AnalysisSetVersion:
    """Return a frozen version of the analysis set ``name`` of ``project``, or refuse."""
    from tether.project.analysis_sets import read_analysis_set_versions
    from tether.services.analysis_sets import find_set

    found = find_set(project, name)
    versions = {v.version: v for v in read_analysis_set_versions(project, found.set_id)}
    if not versions:
        raise RequestRefused(f"the analysis set {name!r} has no frozen version; freeze it first")
    if number is None:
        number = max(versions)
    if number not in versions:
        raise RequestRefused(
            f"the analysis set {name!r} has no version {number}; its versions are "
            f"{', '.join(map(str, sorted(versions)))}"
        )
    return versions[number]


def _over_version(
    composition: PlotComposition, project: Path, version: AnalysisSetVersion
) -> PlotComposition:
    """Return ``composition`` with each series taken from ``version``, or refuse.

    The series of every molecule becomes the whole version. A preset of a condition becomes the
    series with the id of the condition, which a file of any Tether has in the filter (#2640).
    Any other series becomes the one of the version with the name of its selection, or else with
    its label. The name that Tether gave the layer of a condition can also be that of a condition
    group, which the layer takes only when the group holds the condition in ``project``. A label
    of two series is refused, because it does not say which one to draw (#2632). Only a version
    that was frozen by an earlier Tether can have one.
    """
    from tether.project.analysis_sets import OWNER

    parts: dict[str, list[Any]] = {}
    for part in version.series():
        parts.setdefault(part.label, []).append(part)
    called = f"version {version.version} of the analysis set {version.definition.name!r}"
    series = []
    for entry in composition.series:
        named: list[Any] = [version]
        condition = None
        if entry.selection is not None:
            by, value = entry.selection.filter.group or ("", "")
            condition = value if by == "condition" else None
            name = entry.selection.name
            named = parts.get(name if condition is None else condition) or []
            if not named:
                named = parts.get(entry.label) or []
                # The name of the condition, or that with the " (2)" of the window for a name in
                # use, gives no group of other molecules. A person can have typed that name, but
                # the file does not say so, and a wrong figure is worse than a refusal.
                given = re.fullmatch(re.escape(name) + r"( \(\d+\))?", entry.label)
                if condition is not None and given:
                    wanted = (OWNER, condition)  # a figure reads the owner of the set only
                    named = [
                        part
                        for part in named
                        if any((m.project, m.condition_id) == wanted for m in part.molecules)
                    ]
        if not named:
            held = "" if condition is None else f" with the condition {condition!r}"
            way = (
                f". To draw the group {entry.label!r} without that condition, give the group "
                "another name, freeze the set again, and give the series the same name"
            )
            raise RequestRefused(
                f"{called} has no series {entry.label!r}{held}; "
                f"it has {', '.join(map(repr, parts))}{way if entry.label in parts else ''}"
            )
        if len(named) > 1:
            raise RequestRefused(
                f"{called} has {len(named)} series with the label {named[0].label!r}, so Tether "
                "cannot tell which one to draw. Freeze the set again: the freeze says how to give "
                "each series its own label"
            )
        series.append(replace(entry, selection=named[0]))
    return replace(composition, project_path=str(project), series=tuple(series))


def _export_composition(
    composition: PlotComposition,
    stem: Path,
    formats: tuple[str, ...],
    request: PlotRequest,
    created_utc: str | None,
) -> PlotResult:
    """Draw ``composition`` as the Analyze section does, and write its files."""
    from tether.services.compositions import missing_series
    from tether.services.curation_finish import layer_rules
    from tether.services.plots import _verified_frame_times, compose_plot, plot_spec

    missing = missing_series(composition)
    if missing:
        raise CommandFailed("; ".join(f"{label}: {reason}" for label, reason in missing))
    project = composition.project_path
    series, words = list(composition.series), {}
    # The undecided molecules that a finished curation leaves out (ADR-0171), as in the window.
    for k, (keys, rule) in enumerate(layer_rules(project, [s.selection for s in series]) or ()):
        if keys is not None:
            series[k] = replace(series[k], selection=keys)
        if rule.left_out or rule.kept:
            words[series[k].label] = rule.text(
                undecided_join=True, include_rejected=composition.include_rejected
            )
    spec = plot_spec(composition.plot)
    outcome = compose_plot(
        project,
        composition.plot,
        series,
        model_name=composition.model_name,
        states=dict(composition.states),
        frame_times=_verified_frame_times(project) if spec.reads_frame_times else None,
        efficiency=composition.efficiency,
        include_rejected=composition.include_rejected,
        settings=dict(composition.settings),
    )
    if outcome.figure is None:
        raise CommandFailed(outcome.missing or f"{spec.title} cannot be drawn")
    files = export_plot(
        project,
        outcome,
        stem,
        formats=formats,
        data_csv=request.data_csv,
        overwrite=request.overwrite,
        created_utc=created_utc,
    )
    return PlotResult(files, composition, outcome, words)


def _export_version(
    composition: PlotComposition,
    project: Path,
    stem: Path,
    formats: tuple[str, ...],
    request: PlotRequest,
    actor: Actor,
    created_utc: str | None,
) -> PlotResult:
    """Draw ``composition`` over the version, and store its result snapshot in ``project``."""
    from tether.project.core import Project
    from tether.services.snapshots import export_result

    owner = Project.open(project)
    with owner.write_lock():
        version = _set_version(project, str(request.analysis_set), request.set_version)
        composition = _over_version(composition, project, version)
        result = export_result(
            owner,
            composition,
            stem,
            actor,
            formats=formats,
            overwrite=request.overwrite,
            created_utc=created_utc,
        )
    return PlotResult(result.files, composition, result.outcome, {}, result.snapshot)


def run_plot(request: PlotRequest, *, created_utc: str | None = None) -> PlotResult:
    """Draw a saved composition and write its files, all of them or none.

    The figure is the one that **Export figure…** writes for the composition: with the same
    ``created_utc``, the files have the same bytes. Fits that are stale are left out unless
    the series includes them, and a mix of frame times is refused, as in the window. A series
    that its project cannot give is an error: the figure is never drawn without it.

    With ``project``, a series of every molecule is every molecule of that project, and any
    other series is its filter, run in that project now. When ``project`` is the project of
    the composition, the series keep the molecules they name.

    Raises
    ------
    RequestRefused
        The composition or an option cannot be used, a file exists and ``overwrite`` is not
        set, the analysis set has no such version or series, two series of the version have the
        label of a series, or a series has no filter to take to ``project``. Nothing is written.
    CommandFailed
        The plot cannot be drawn, or a file or the snapshot cannot be written.
    """
    from tether.project.lock import LockError
    from tether.services.compositions import _refit, read_composition
    from tether.services.curation_finish import _actor

    stem, formats = _figure_output(request)
    if request.analysis_set is None and (request.set_version, request.by, request.policy) != (
        None,
        None,
        None,
    ):
        raise RequestRefused("a version, a person or a policy needs an analysis set (--set)")
    composition = read_composition(request.composition)
    project = Path(composition.project_path if request.project is None else request.project)
    if not project.is_file():
        raise RequestRefused(f"the project {project} cannot be found")
    likely = [stem.with_name(f"{stem.name}.{fmt}") for fmt in (*formats, "provenance.json")]
    try:
        targets = list(likely)
        if request.data_csv or request.analysis_set is not None:
            # The plot decides which data tables there are, so each name that one can have counts.
            targets += [p for p in stem.parent.iterdir() if _is_data_table(p.name, stem.name)]
        for target in targets:
            for source in (project, Path(request.composition)):
                if target.exists() and os.path.samefile(target, source):
                    raise RequestRefused(f"the figure would replace {source}; give another name")
        if not request.overwrite:
            _refuse_existing(likely)  # before the draw; checked again when the files are placed
        named = Path(composition.project_path)
        same = named.exists() and os.path.samefile(project, named)
        if not same:  # a fit of one project says nothing about the fit of another one (#2149)
            series = tuple(
                entry
                if entry.model is None
                else replace(entry, model=replace(entry.model, fit=None))
                for entry in composition.series
            )
            composition = replace(composition, fit=None, series=series)
        if request.analysis_set is not None:
            actor = _actor(request.by, request.policy, "a result snapshot")
            result = _export_version(
                composition, project, stem, formats, request, actor, created_utc
            )
        else:
            if not same:
                composition = _in_project(composition, project.resolve())
            result = _export_composition(composition, stem, formats, request, created_utc)
    except FileExistsError as exc:
        raise RequestRefused(str(exc)) from exc
    except (OSError, ValueError, KeyError, LockError) as exc:
        raise CommandFailed(error_text(exc)) from exc
    written = [*result.files.paths.values(), *result.files.data_paths.values()]
    # After the draw, so that no fit saved while the command runs is drawn without a word.
    refit = _refit(result.composition)
    return replace(result, left_behind=files_left_behind(stem, written), refit=refit)
