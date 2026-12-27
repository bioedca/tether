# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``results`` service commands: list, show and export result snapshots (#944).

``tether results list`` and ``show`` read the snapshots of a project
([`tether.project.snapshots`][], ADR-0178), also the stale ones. ``export`` writes the data
tables of one snapshot to a folder, with the bytes and the names that the first export had, and
the record of the snapshot.

A project holds no figure file. The record has the name, the size and the SHA-256 of each one,
and says what the figure was drawn from.

No command here writes a project. The commands import the core only when they run (ADR-0100).
"""

from __future__ import annotations

import dataclasses
import tempfile
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.project.snapshots import ResultSnapshot

__all__ = [
    "ResultsExportRequest",
    "ResultsExportResult",
    "ResultsListRequest",
    "ResultsListResult",
    "ResultsShowRequest",
    "ResultsShowResult",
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
    """Write the data tables and the record of the snapshot ``result`` to the folder ``output``.

    ``force`` replaces the files of these names that are there; without it they are refused.
    """

    COMMAND: ClassVar[str] = "results export"
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project", "output")

    result: int
    output: str
    force: bool = False


@dataclasses.dataclass(frozen=True)
class ResultsListResult:
    """The snapshots, oldest first, and the name of each analysis set by its id."""

    project: Path
    results: tuple[ResultSnapshot, ...]
    set_names: dict[str, str]


@dataclasses.dataclass(frozen=True)
class ResultsShowResult:
    """One snapshot, and the name of its analysis set."""

    project: Path
    result: ResultSnapshot
    set_name: str


@dataclasses.dataclass(frozen=True)
class ResultsExportResult:
    """The files that the command wrote: each table by its name, and the record."""

    project: Path
    result: ResultSnapshot
    tables: dict[str, Path]
    record: Path


def _read(project: str) -> tuple[Path, list[ResultSnapshot], dict[str, str]]:
    from tether.project.analysis_sets import read_analysis_sets
    from tether.project.core import Project
    from tether.project.snapshots import read_result_snapshots

    try:
        path = Project.open(project).path
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {project}: {exc}") from exc
    try:
        names = {i: s.definition.name for i, s in read_analysis_sets(path).items()}
        return path, read_result_snapshots(path), names
    except (OSError, KeyError, ValueError) as exc:
        raise CommandFailed(f"cannot read the results of {path.name}: {exc}") from exc


def _one(project: str, number: int) -> tuple[Path, ResultSnapshot, str]:
    path, results, names = _read(project)
    for result in results:
        if result.version == number:
            return path, result, names.get(result.set_id, result.set_id)
    raise RequestRefused(f"{path.name} has no result {number}")


def run_list(request: ResultsListRequest) -> ResultsListResult:
    """List the snapshots (a read)."""
    path, results, names = _read(request.project)
    return ResultsListResult(path, tuple(results), names)


def run_show(request: ResultsShowRequest) -> ResultsShowResult:
    """Read one snapshot; refuse a number that the project does not have."""
    return ResultsShowResult(*_one(request.project, request.result))


def _is_plain(name: str) -> bool:
    """Whether ``name`` is a file name with no folder, on each platform."""
    return (
        name not in ("", ".", "..")
        and PureWindowsPath(name).name == name
        and not any(c in name for c in '/\\:*?"<>|')
        and name.isprintable()
    )


def _contents(result: ResultSnapshot) -> dict[str, tuple[str, bytes]]:
    """Return the file name and the bytes of each table, by the name of the table."""
    out = {}
    for name, file in result.tables.items():
        if not _is_plain(file.file):  # a project can come from another person
            raise CommandFailed(f"the table {name!r} has a file name with a folder: {file.file!r}")
        try:
            out[name] = (file.file, result.table(name).encode())
        except KeyError as exc:  # a copy of some molecules, which says so
            raise CommandFailed(str(exc.args[0])) from exc
        except (OSError, ValueError) as exc:
            raise CommandFailed(str(exc)) from exc
    return out


def run_export(request: ResultsExportRequest) -> ResultsExportResult:
    """Write the tables and the record, all of them or none.

    Raises
    ------
    tether.services.base.RequestRefused
        The project has no such result, or a file is there and ``force`` is not set.
    tether.services.base.CommandFailed
        The project does not hold the tables, a table does not match its SHA-256, or a file
        cannot be written.
    """
    path, result, _ = _one(request.project, request.result)
    folder = Path(request.output)
    contents = _contents(result)
    record = f"result-{result.version}.json"
    files = [*contents.values(), (record, result.document.encode())]
    names = [name.casefold() for name, _ in files]
    if len(set(names)) != len(names):
        raise CommandFailed(f"two files of the result {result.version} have one name")
    try:
        _write(folder, files, record, force=request.force)
    except (OSError, TimeoutError) as exc:
        raise CommandFailed(f"cannot write the result to {folder}: {exc}") from exc
    tables = {table: folder / name for table, (name, _) in contents.items()}
    return ResultsExportResult(path, result, tables, folder / record)


def _write(folder: Path, files: list[tuple[str, bytes]], record: str, *, force: bool) -> None:
    from tether.services.exports import _destination_guard, _drop, _place

    if folder.exists() and not folder.is_dir():
        raise RequestRefused(f"{folder} is not a folder")
    folder.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=folder, prefix=".tether-export-") as temporary,
        _destination_guard(folder / record),
    ):
        staged = Path(temporary)
        there = [name for name, _ in files if (folder / name).exists()]
        if there and not force:
            raise RequestRefused(f"{folder} has {', '.join(there)} already; nothing was written")
        for name, data in files:
            (staged / name).write_bytes(data)
        kept, _ = _place([(staged / name, folder / name) for name, _ in files], staged / record)
        _drop(kept)
