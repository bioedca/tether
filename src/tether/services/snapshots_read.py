# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``results`` service commands: list, show and export result snapshots (#944).

``tether results list`` and ``show`` read the snapshots of a project
([`tether.project.snapshots`][], ADR-0178), also the stale ones. ``export`` writes the data
tables of one snapshot to a folder, with the bytes and the names that the first export had, and
the record of the snapshot.

``list`` and ``show`` also compare each snapshot with the data as it is now
([`check_result_snapshots`][tether.project.snapshots.check_result_snapshots], #2657).

A project holds no figure file. The record has the name, the size and the SHA-256 of each one,
and says what the figure was drawn from.

No command here writes a project. The commands import the core only when they run (ADR-0100).
"""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.project.snapshots import ResultSnapshot, SnapshotCheck

__all__ = [
    "ResultsExportRequest",
    "ResultsExportResult",
    "ResultsListRequest",
    "ResultsListResult",
    "ResultsShowRequest",
    "run_export",
    "run_list",
    "run_show",
]


@dataclasses.dataclass(frozen=True, kw_only=True)
class _ReadRequest(Request):
    """A request that only reads ``project``."""

    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str

    def writes_project(self) -> bool:
        """Return ``False``: the command only reads the project."""
        return False


@dataclasses.dataclass(frozen=True, kw_only=True)
class ResultsListRequest(_ReadRequest):
    """List each result snapshot of ``project``."""

    COMMAND: ClassVar[str] = "results list"


@dataclasses.dataclass(frozen=True, kw_only=True)
class ResultsShowRequest(_ReadRequest):
    """Read the result snapshot with the number ``result``."""

    COMMAND: ClassVar[str] = "results show"

    result: int


@dataclasses.dataclass(frozen=True, kw_only=True)
class ResultsExportRequest(_ReadRequest):
    """Write the data tables and the record of ``result`` to the new folder ``output``."""

    COMMAND: ClassVar[str] = "results export"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "output")

    result: int
    output: str


@dataclasses.dataclass(frozen=True)
class ResultsListResult:
    """The snapshots, oldest first, or the one asked for; and the name of each set by its id.

    ``elsewhere`` is only for the one asked for: how many molecules each of its series left out,
    because they are in projects that the figure does not read. It is ``None`` where the result
    does not tell ([`ResultSnapshot.elsewhere`][tether.project.snapshots.ResultSnapshot.elsewhere]).
    ``checks`` says, by the number of each result, why it is stale and what was not compared.
    """

    project: Path
    results: tuple[ResultSnapshot, ...]
    set_names: dict[str, str]
    checks: dict[int, SnapshotCheck] = dataclasses.field(default_factory=dict)
    elsewhere: tuple[int | None, ...] = ()


@dataclasses.dataclass(frozen=True)
class ResultsExportResult:
    """The files that the command wrote: each table by its name, and the record."""

    project: Path
    result: ResultSnapshot
    tables: dict[str, Path]
    record: Path


def run_list(request: ResultsListRequest) -> ResultsListResult:
    """List the snapshots, and compare each with the data now (a read)."""
    return _checked(_read(request))


def _read(request: _ReadRequest) -> ResultsListResult:
    from tether.project.analysis_sets import read_analysis_sets
    from tether.project.snapshots import read_result_snapshots
    from tether.services.scan import _open

    path = _open(request.project).path
    try:
        names = {i: s.definition.name for i, s in read_analysis_sets(path).items()}
        return ResultsListResult(path, tuple(read_result_snapshots(path)), names)
    except (OSError, KeyError, ValueError) as exc:
        raise CommandFailed(f"cannot read the results of {path.name}: {exc}") from exc


def _checked(listed: ResultsListResult) -> ResultsListResult:
    from tether.project.snapshots import check_result_snapshots

    try:
        checks = check_result_snapshots(listed.project, listed.results)
    except OSError as exc:
        raise CommandFailed(f"cannot read the results of {listed.project.name}: {exc}") from exc
    return dataclasses.replace(listed, checks=checks)


def run_show(request: ResultsShowRequest) -> ResultsListResult:
    """Read one snapshot, compare it, and count the molecules it left out for their project."""
    shown = _checked(_one(request))
    (result,) = shown.results
    try:
        return dataclasses.replace(shown, elsewhere=result.elsewhere())
    except (OSError, KeyError, ValueError) as exc:
        reason = exc.args[0] if exc.args else exc
        raise CommandFailed(
            f"cannot read the analysis set of result {result.version}: {reason}"
        ) from exc


def _one(request: ResultsShowRequest | ResultsExportRequest) -> ResultsListResult:
    """Read one snapshot; refuse a number that the project does not have."""
    listed = _read(request)
    found = tuple(r for r in listed.results if r.version == request.result)
    if not found:
        raise RequestRefused(f"{listed.project.name} has no result {request.result}")
    return dataclasses.replace(listed, results=found)


def _is_plain(name: str) -> bool:
    """Whether ``name`` is a file name with no folder, on each platform."""
    return (
        name not in ("", ".", "..")
        and PureWindowsPath(name).name == name
        and not any(c in name for c in '/\\:*?"<>|')
        and name.isprintable()
    )


def run_export(request: ResultsExportRequest) -> ResultsExportResult:
    """Write the tables and the record.

    Raises
    ------
    tether.services.base.RequestRefused
        The project has no such result, or ``output`` is there already.
    tether.services.base.CommandFailed
        The project does not hold the tables, a table does not match its SHA-256, or a file
        cannot be written.
    """
    shown = _one(request)
    (result,) = shown.results
    folder = Path(request.output)
    if folder.exists():
        raise RequestRefused(f"{folder} is there already; nothing was written")
    tables = {name: folder / file.file for name, file in result.tables.items()}
    record = folder / f"result-{result.version}.json"
    try:
        # Every table is read and checked before the folder is made.
        files = [(path, result.table(name).encode()) for name, path in tables.items()]
    except (OSError, KeyError, ValueError) as exc:  # a copy without the tables says so
        raise CommandFailed(str(exc.args[0]) if exc.args else str(exc)) from exc
    if not all(_is_plain(path) for path in (f.file for f in result.tables.values())):
        raise CommandFailed(f"a table of the result {result.version} has a file name with a folder")
    try:
        folder.mkdir(parents=True)
    except OSError as exc:
        raise CommandFailed(f"cannot make the folder {folder}: {exc}") from exc
    try:
        for path, content in [*files, (record, result.document.encode())]:
            with path.open("xb") as fh:  # two files with one name are refused
                fh.write(content)
    except OSError as exc:
        shutil.rmtree(folder, ignore_errors=True)  # no incomplete result stays
        raise CommandFailed(f"cannot write the result to {folder}: {exc}") from exc
    return ResultsExportResult(shown.project, result, tables, record)
