# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``import`` service command: movies appended to one project, with extraction (#1610).

The command-line route of the import page (#913), part 3 of #914. The maintainer's choice
on #914 is that an import *is* an extraction: the source registry (#912) records a movie
only once its ``/movies`` row exists, so [`run`][] extracts each movie into the project,
the way ``tether batch --into`` does (#1151), and then reads back the registry records
that the extraction wrote. It changes nothing in the core: the first movie creates the
project with [`extract_movie`][tether.project.extract.extract_movie], and each later one is
appended under the project's writer lock with
[`add_movie_to_project`][tether.project.extract.add_movie_to_project], which records both
files of a movie pair with their roles (#909).

A frame time given with the request (``frame_time``, #911) goes to each imported movie
whose file records none, with origin ``user`` and **not** verified: only the separate
confirm (``tether metadata --confirm-frame-time``) verifies it. A movie whose file records
a frame time keeps it, and the result says so.

The imaging and HDF5 stack is imported when the command runs (ADR-0100).
"""

from __future__ import annotations

import dataclasses
import math
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused
from tether.services.profile import ExtractionFields, frame_steps_from_text

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.project.sources import SourceRecord
    from tether.services.movie_import import FrameTime

__all__ = ["ImportFailure", "ImportRequest", "ImportResult", "ImportedMovie", "run"]


@dataclasses.dataclass(frozen=True, kw_only=True)
class ImportRequest(ExtractionFields, Request):
    """Append each movie to the one ``.tether`` project ``into``, with extraction.

    The extraction fields are inherited from
    [`ExtractionFields`][tether.services.profile.ExtractionFields] and mean what they mean
    for ``tether extract``; ``tether import --profile`` sets all of them.

    Attributes
    ----------
    movies
        The movies, in the order they are appended. With ``acceptor_movie``, exactly one:
        the donor movie of the pair.
    into
        The project; the first movie creates it when it does not exist.
    acceptor_movie
        The acceptor movie of a movie pair (#909), or ``None``.
    tmap, tdat, map_path, map_optics, confirm_optics
        As for ``tether extract``, applied to every movie.
    frame_steps, map_frame_steps
        As for ``tether extract`` (#1435), applied to every movie.
    adapter
        The reader that must open every movie, as for ``tether extract``, or ``None``.
    frame_time
        Seconds per frame for each movie whose file records none (#911), recorded with
        origin ``user`` and not verified; ``None`` gives none.
    """

    COMMAND: ClassVar[str] = "import"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = (
        "movies",
        "into",
        "acceptor_movie",
        "tmap",
        "tdat",
        "map_path",
    )
    PROJECT_FIELD: ClassVar[str | None] = "into"

    movies: tuple[str, ...]
    into: str
    acceptor_movie: str | None = None
    tmap: str | None = None
    tdat: str | None = None
    map_path: str | None = None
    map_optics: str | None = None
    confirm_optics: bool = False
    frame_steps: str | None = None
    map_frame_steps: str | None = None
    adapter: str | None = None
    frame_time: float | None = None


@dataclasses.dataclass(frozen=True)
class ImportedMovie:
    """One movie the command appended.

    ``sources`` are the registry records of its files (#912): one, or two for a movie
    pair, the donor first. ``frame_time`` is its frame time with the origin (#911).
    ``created`` is true for the movie that created the project. ``note`` says why a
    requested frame time was not applied, or is empty.
    """

    movie: str
    movie_id: str
    n_molecules: int
    created: bool
    sources: tuple[SourceRecord, ...]
    frame_time: FrameTime | None
    note: str = ""


@dataclasses.dataclass(frozen=True)
class ImportFailure:
    """One movie that is not in the project: the project is as it was before it."""

    movie: str
    error: str


@dataclasses.dataclass(frozen=True)
class ImportResult:
    """The outcome of an ``import`` command, one entry for each movie, in order."""

    project: str
    imported: tuple[ImportedMovie, ...]
    failed: tuple[ImportFailure, ...]

    @property
    def ok(self) -> bool:
        """Whether every movie was appended."""
        return not self.failed


def _check(request: ImportRequest) -> None:
    """Refuse a request that cannot start, before any movie is read."""
    if not request.movies:
        raise RequestRefused("give at least one movie to import")
    if request.acceptor_movie is not None and len(request.movies) != 1:
        raise RequestRefused(
            "--acceptor-movie pairs one donor movie with one acceptor movie; give exactly "
            f"one movie with it, not {len(request.movies)}"
        )
    if request.tdat is not None and request.sets_detection():
        raise RequestRefused(
            "--detection-mode/--detection-threshold cannot be combined with --tdat "
            "(the .tdat supplies the detection mode); pass one or the other"
        )
    if request.frame_time is not None and not (
        math.isfinite(request.frame_time) and request.frame_time > 0.0
    ):
        raise RequestRefused(
            f"--frame-time must be a finite number of seconds above zero, not {request.frame_time}"
        )


def _append(request: ImportRequest, movie: str, settings: dict[str, Any]) -> tuple[Any, bool]:
    """Extract ``movie`` into the project; return the summary and whether it created it."""
    from tether.project.extract import add_movie_to_project, extract_movie  # noqa: PLC0415
    from tether.project.lock import publish_lock  # noqa: PLC0415

    project = Path(request.into)
    kwargs: dict[str, Any] = {
        "tmap": request.tmap,
        "tdat": request.tdat,
        "map_path": request.map_path,
        "acceptor_movie": request.acceptor_movie,
        "map_optics": request.map_optics,
        "confirm_optics": request.confirm_optics,
        **settings,
    }
    if not os.path.lexists(project):
        # A new path is published only while it is still absent, so no lock is needed;
        # a project that appeared meanwhile is refused, never replaced (as batch --into).
        return extract_movie(movie, project, **kwargs), True
    with publish_lock(project) as guard:
        return add_movie_to_project(project, movie, publish_guard=guard, **kwargs), False


def _give_frame_time(project: Path, movie_id: str, seconds: float) -> tuple[FrameTime, str]:
    """Record ``seconds`` for a movie whose file records no frame time (#911).

    Return the movie's frame time and a note, empty when ``seconds`` was recorded. The
    movie is already in the project, so a frame time that cannot be recorded is a note
    and not a failure of the import.
    """
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415
    from tether.services.movie_import import give_frame_time, read_frame_times  # noqa: PLC0415

    current = next(t for t in read_frame_times(project) if t.movie_id == movie_id)
    if current.origin != "unknown":
        return current, (
            f"the file records a frame time of {current.seconds:g} s, which is kept; "
            "--frame-time was not applied (tether metadata --frame-time replaces it)"
        )
    handle = Project.open(project)
    try:
        handle.acquire_lock()
    except (LockError, OSError) as exc:
        return current, f"--frame-time was not recorded: {exc}"
    try:
        return give_frame_time(handle, movie_id, seconds), ""
    except CommandFailed as exc:
        return current, f"--frame-time was not recorded: {exc}"
    finally:
        handle.release_lock()


def _import_one(request: ImportRequest, movie: str, settings: dict[str, Any]) -> ImportedMovie:
    from tether.project.sources import read_sources  # noqa: PLC0415
    from tether.services.movie_import import read_frame_times  # noqa: PLC0415

    summary, created = _append(request, movie, settings)
    project = Path(request.into)
    movie_id = str(summary.movie_id)
    note = ""
    if request.frame_time is not None:
        frame_time, note = _give_frame_time(project, movie_id, request.frame_time)
    else:
        frame_time = next((t for t in read_frame_times(project) if t.movie_id == movie_id), None)
    sources = tuple(r for r in read_sources(project) if r.movie_id == movie_id)
    return ImportedMovie(
        movie=movie,
        movie_id=movie_id,
        n_molecules=int(summary.n_molecules),
        created=created,
        sources=sources,
        frame_time=frame_time,
        note=note,
    )


def run(request: ImportRequest) -> ImportResult:
    """Run *request*: append each movie in turn, and go on after one that fails.

    Raises [`RequestRefused`][tether.services.base.RequestRefused] for a request that cannot
    start, and [`CommandFailed`][tether.services.base.CommandFailed] for a reader that
    ``adapter`` does not name. A movie that cannot be appended (an extraction error, a
    movie already in the project, a lost lock) is an [`ImportFailure`][] and leaves the
    project as it was.
    """
    from tether.project.extract import ExtractionError  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415
    from tether.services.extract import check_adapter  # noqa: PLC0415

    _check(request)
    if request.adapter is not None:
        named = request.movies + (
            (request.acceptor_movie,) if request.acceptor_movie is not None else ()
        )
        check_adapter(request.adapter, named)
    try:
        # Read once, so a value that every movie would refuse is refused before any is read.
        settings = {
            "options": request.extract_options(),
            "frame_steps": frame_steps_from_text(request.frame_steps),
            "map_frame_steps": frame_steps_from_text(request.map_frame_steps, "map_frame_steps"),
        }
    except ExtractionError as exc:
        raise RequestRefused(str(exc)) from exc
    imported: list[ImportedMovie] = []
    failed: list[ImportFailure] = []
    for movie in request.movies:
        try:
            imported.append(_import_one(request, movie, settings))
        except (ExtractionError, LockError, OSError) as exc:
            failed.append(ImportFailure(movie=movie, error=str(exc)))
    return ImportResult(project=request.into, imported=tuple(imported), failed=tuple(failed))
