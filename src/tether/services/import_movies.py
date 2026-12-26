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

Each appended movie keeps two verdicts of its extraction summary (#1631), as
``tether extract`` reports them: the advisory donor-side check (#646, ADR-0070), with the
sentence ``tether extract`` prints for it, and the registration RMS with the gate it was
judged against, flagged when it is over that gate. A skipped movie has neither.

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
    from tether.imaging.side_check import DonorSideCheck
    from tether.project.sources import SourceRecord
    from tether.services.movie_import import FrameTime

__all__ = [
    "ImportFailure",
    "ImportRequest",
    "ImportResult",
    "ImportedMovie",
    "RegistrationCheck",
    "run",
]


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
class RegistrationCheck:
    """The registration of one appended movie, as its extraction summary gives it (#1631).

    ``rms_residual`` is the control-point RMS in pixels, or ``None`` when it is unknown
    (an imported ``.tmap`` measured at no control points), and ``rms_gate`` the gate it
    was judged against: the request's ``rms_gate``, or a map file's own gate (#353), or
    ``None`` when that gate is not a finite number, so the JSON report stays strict JSON.
    ``low_confidence`` is true when the RMS is over the gate; the core then tags every
    molecule of the movie ``low-confidence-registration``.
    """

    rms_residual: float | None
    rms_gate: float | None
    n_control_points: int
    low_confidence: bool


@dataclasses.dataclass(frozen=True)
class ImportedMovie:
    """One movie that is in the project after the command: appended, or already there.

    ``sources`` are the registry records of its files (#912): one, or two for a movie
    pair, the donor first. ``frame_time`` is its frame time with the origin (#911).
    ``created`` is true for the movie that created the project. ``skipped`` is true for a
    movie whose content the project already held, which is not appended again (as
    ``tether batch --into``), so running the same import again, or resuming a recipe,
    finishes rather than fails; ``n_molecules`` is then ``0``. ``note`` says why a
    requested frame time was not applied, or that a record of the movie could not be read
    back after it went in (``frame_time`` is then ``None``, or ``sources`` empty), or is
    empty.

    ``donor_side_check`` is the advisory donor-side check of the extraction (#646), or
    ``None``, and ``donor_side_note`` the sentence ``tether extract`` prints for it: the
    evidence and, for swapped halves, the remedy, which for a movie pair is to exchange
    the two files (#914). ``registration`` is the registration of the extraction. A
    skipped movie was not extracted, so all three are empty (#1631).
    """

    movie: str
    movie_id: str
    n_molecules: int
    created: bool
    sources: tuple[SourceRecord, ...]
    frame_time: FrameTime | None
    note: str = ""
    skipped: bool = False
    donor_side_check: DonorSideCheck | None = None
    donor_side_note: str = ""
    registration: RegistrationCheck | None = None

    @property
    def donor_side_swapped(self) -> bool:
        """Whether the donor-side check warns that the halves (or files) look swapped."""
        return self.donor_side_check is not None and self.donor_side_check.swapped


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
        """Whether every movie is in the project."""
        return not self.failed

    @property
    def n_failed(self) -> int:
        """The number of movies that are not in the project; a recipe step fails on any."""
        return len(self.failed)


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


def _refuse_non_project(project: Path) -> None:
    """Refuse an existing ``project`` that is not a project this app opens (#1662).

    The check is the first one the core's append makes, read-only, so a file that is not
    HDF5, has no ``.tether`` marker or a part of its skeleton missing, or is newer than
    this app fails with the line
    [`add_movie_to_project`][tether.project.extract.add_movie_to_project] gives. It runs
    before the file's tables are read and before its writer lock is taken, so such a file
    gets no lock file beside it. A project that cannot take another movie (layers that
    are not aligned with ``/molecules``) passes: a movie it holds is still skipped, and
    the core's append refuses any other under the lock.
    """
    from tether.io.schema import assert_is_compatible_project  # noqa: PLC0415
    from tether.project.extract import ExtractionError  # noqa: PLC0415

    try:
        assert_is_compatible_project(project)
    except Exception as exc:  # as the core's append, which wraps the same check
        raise ExtractionError(f"cannot append to {project.name}: {exc}") from exc


def _append(
    request: ImportRequest, movie: str, settings: dict[str, Any]
) -> tuple[Any, bool, str | None]:
    """Extract ``movie`` into the project, unless it is there once the writer lock is held.

    Return the summary (``None`` when nothing was appended), whether the movie created
    the project, and the ``movie_id`` of the project's movie with ``movie``'s content
    when another writer appended it since the read before the lock (``None`` otherwise).
    """
    from tether.project.batch_inputs import _is_free  # noqa: PLC0415, PLC2701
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
    if _is_free(project):
        # A new path is published only while it is still absent, so no lock is needed;
        # a project that appeared meanwhile is refused, never replaced (as batch --into).
        return extract_movie(movie, project, **kwargs), True, None
    with publish_lock(project) as guard:
        # Another writer may have appended this movie since the read before the lock;
        # read again now that nobody else can, so it is a skip and not the core's
        # duplicate refusal (as batch --into).
        guard()
        existing = _present(request, movie)
        if existing is not None:
            return None, False, existing
        return add_movie_to_project(project, movie, publish_guard=guard, **kwargs), False, None


def _present(request: ImportRequest, movie: str) -> str | None:
    """Return the ``movie_id`` of the project's movie with ``movie``'s content, or ``None``.

    The content is what the core's duplicate check compares (the ``/movies.sha256`` of the
    movie, or of the pair, #909). A movie is hashed only when the project holds a movie of
    its file size, as ``tether batch --into`` does (#1151). A file that is not a project is
    refused before this reads it (#1662); one without the ``/movies`` table holds no movie,
    so this is ``None``.
    """
    import h5py  # noqa: PLC0415

    from tether.io.pair import pair_sha256  # noqa: PLC0415
    from tether.io.schema import TABLE  # noqa: PLC0415

    # The core's own content identity, which tether.project.batch_inputs also reads.
    from tether.project.extract import _hash_movie  # noqa: PLC0415, PLC2701

    project = Path(request.into)
    if not os.path.lexists(project):
        return None
    with h5py.File(project, "r") as f:
        movies = f.get("movies")
        if not isinstance(movies, h5py.Group) or not isinstance(movies.get(TABLE), h5py.Dataset):
            return None
        table = movies[TABLE][:]
    size = Path(movie).stat().st_size
    rows = [row for row in table if int(row["file_size"]) in (size, 0)]
    if not rows:
        return None
    sha256 = _hash_movie(Path(movie))[0]
    if request.acceptor_movie is not None:
        sha256 = pair_sha256(sha256, _hash_movie(Path(request.acceptor_movie))[0])

    def text(value: object) -> str:
        return value.decode("utf-8") if isinstance(value, bytes) else str(value)

    for row in rows:
        if text(row["sha256"]).lower() == sha256.lower():
            return text(row["movie_id"])
    return None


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
        return current, _kept(current)
    handle = Project.open(project)
    try:
        handle.acquire_lock()
    except (LockError, OSError) as exc:
        return current, f"--frame-time was not recorded: {exc}"
    try:
        # Another writer may have recorded a frame time while this one waited for the
        # lock; read it again now that nobody else can, and keep that value.
        current = next(t for t in read_frame_times(project) if t.movie_id == movie_id)
        if current.origin != "unknown":
            return current, _kept(current)
        return give_frame_time(handle, movie_id, seconds), ""
    except CommandFailed as exc:
        return current, f"--frame-time was not recorded: {exc}"
    finally:
        handle.release_lock()


def _kept(current: FrameTime) -> str:
    """Return the note for a movie that records a frame time already, which is kept."""
    where = "the file records" if current.origin == "file" else "the project records"
    return (
        f"{where} a frame time of {current.seconds:g} s, which is kept; "
        "--frame-time was not applied (tether metadata --frame-time replaces it)"
    )


def _finite(value: float) -> float | None:
    """Return ``value`` as a float, or ``None`` when it is not a finite number."""
    number = float(value)
    return number if math.isfinite(number) else None


def _verdicts(
    request: ImportRequest, movie: str, summary: Any
) -> tuple[DonorSideCheck | None, str, RegistrationCheck]:
    """Return the donor-side check, its sentence and the registration of ``summary``.

    The sentence is the one ``tether extract`` prints for the same check (#1631).
    """
    gate = request.rms_gate if summary.rms_gate is None else summary.rms_gate
    registration = RegistrationCheck(
        # An imported .tmap without control points leaves the RMS unknown (NaN), and a
        # map file's own gate is checked only to be above zero; neither is JSON.
        rms_residual=_finite(summary.rms_residual),
        rms_gate=_finite(gate),
        n_control_points=int(summary.n_control_points),
        low_confidence=bool(summary.low_confidence_registration),
    )
    check = summary.donor_side_check
    if check is None:
        return None, "", registration
    if check.swapped and request.acceptor_movie is not None:
        # A pair takes no --donor-side and no layout: its channels are its two files,
        # so the remedy is to exchange them (#914), worded as tether extract words it.
        note = (
            f"{check.n_swapped} of {check.n_events} bleach events are consistent with "
            "swapped donor and acceptor files; extract the pair again with the two files "
            f"exchanged ({os.path.basename(request.acceptor_movie)} as the movie and "
            f"{os.path.basename(movie)} as --acceptor-movie)"
        )
    else:
        note = check.describe(
            donor_side=request.donor_side,
            # A .tmap or a map file sets the channel split, not --donor-side.
            imported_map=summary.registration_source != "native",
            map_file=None if request.map_path is None else os.path.basename(request.map_path),
            channel_layout=summary.channel_layout,
        )
    return check, note, registration


def _import_one(request: ImportRequest, movie: str, settings: dict[str, Any]) -> ImportedMovie:
    from tether.project.batch_inputs import _is_free  # noqa: PLC0415, PLC2701
    from tether.project.sources import read_sources  # noqa: PLC0415
    from tether.services.movie_import import read_frame_times  # noqa: PLC0415

    project = Path(request.into)
    existing = None
    if not _is_free(project):
        _refuse_non_project(project)
        existing = _present(request, movie)
    if existing is None:
        summary, created, existing = _append(request, movie, settings)
    check: DonorSideCheck | None = None
    check_note = ""
    registration: RegistrationCheck | None = None
    if existing is None:
        movie_id, n_molecules = str(summary.movie_id), int(summary.n_molecules)
        check, check_note, registration = _verdicts(request, movie, summary)
    else:
        movie_id, n_molecules, created = existing, 0, False
    # The movie is in the project from here on: a read-back that fails is a note on it,
    # never a failure of the import, and the next movie is still tried.
    notes: list[str] = []
    frame_time: FrameTime | None = None
    try:
        if request.frame_time is not None:
            frame_time, note = _give_frame_time(project, movie_id, request.frame_time)
            notes.append(note)
        else:
            frame_time = next(
                (t for t in read_frame_times(project) if t.movie_id == movie_id), None
            )
    except CommandFailed as exc:
        notes.append(f"the frame time could not be read back: {exc}")
    try:
        sources = tuple(r for r in read_sources(project) if r.movie_id == movie_id)
    except OSError as exc:
        sources = ()
        notes.append(f"the source records could not be read back: {exc}")
    note = "; ".join(n for n in notes if n)
    return ImportedMovie(
        movie=movie,
        movie_id=movie_id,
        n_molecules=n_molecules,
        created=created,
        sources=sources,
        frame_time=frame_time,
        note=note,
        skipped=existing is not None,
        donor_side_check=check,
        donor_side_note=check_note,
        registration=registration,
    )


def run(request: ImportRequest) -> ImportResult:
    """Run *request*: append each movie in turn, and go on after one that fails.

    Raises [`RequestRefused`][tether.services.base.RequestRefused] for a request that cannot
    start, and [`CommandFailed`][tether.services.base.CommandFailed] for an ``adapter`` that
    names no reader. A movie that cannot be appended (an extraction error, a lost lock, an
    unreadable file, a file that the ``adapter`` reader does not open, an ``into`` that is not
    a project) is an [`ImportFailure`][] and leaves the project as it was; a movie already in
    the project is skipped, not appended again. An ``into`` that is not a project is refused
    before its writer lock is taken, so no lock file is left beside it (#1662). The empty
    file that a killed publish left counts as absent, so the first movie creates the
    project there (#2366).
    """
    from tether.project.extract import ExtractionError  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415
    from tether.services.extract import check_adapter  # noqa: PLC0415

    _check(request)
    if request.adapter is not None:
        # The name alone, once; each movie's reader is checked in the loop below, so a
        # movie the reader does not open fails on its own and the next is still tried.
        check_adapter(request.adapter, ())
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
        if request.adapter is not None:
            files = (movie,) + (
                (request.acceptor_movie,) if request.acceptor_movie is not None else ()
            )
            try:
                check_adapter(request.adapter, files)
            except CommandFailed as exc:
                failed.append(ImportFailure(movie=movie, error=str(exc)))
                continue
        try:
            imported.append(_import_one(request, movie, settings))
        except (ExtractionError, LockError, OSError) as exc:
            failed.append(ImportFailure(movie=movie, error=str(exc)))
    return ImportResult(project=request.into, imported=tuple(imported), failed=tuple(failed))
