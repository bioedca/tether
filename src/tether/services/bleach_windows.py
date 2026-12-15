# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mark photobleach for all molecules: the **P** key over a whole movie (#1959, PRD §7.3).

The trace panel's **P** key ends one molecule's analysis window at its summed-intensity
photobleach, by [`summed_bleach_frame`][tether.services.curation.summed_bleach_frame]. The
registered service command ``mark-photobleach`` ([`MarkPhotobleachRequest`][], [`run`][]) runs
that same detection for every molecule of a movie, or of the whole project, and writes each
window the way **P** writes it: the window's start is kept and its end moves to the first
bleached frame. It adds no detection rule and no threshold, and it changes no stored E value.

A molecule whose window is already narrower than its ``frame_range`` is skipped: that is the
store's sign of a window a curator set, which a photobleach pass also leaves alone
([`compute_photobleach`][tether.project.photobleach.compute_photobleach]). A molecule whose
summed intensity has no bleach step inside the trace, or bleaches at its first frame, is
counted as *not found* and keeps its window, as **P** would leave it.

The application's **Curation → Mark photobleach for all molecules** calls
[`mark_photobleach_held`][] under its session lock and puts the result on its undo list as one
step; ``tether mark-photobleach`` calls [`run`][], which takes the project's lock. The detection
of every molecule runs before the first write, so a detection that fails writes nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

__all__ = [
    "MarkPhotobleachIncomplete",
    "MarkPhotobleachRequest",
    "MarkPhotobleachResult",
    "mark_photobleach_held",
    "movie_molecule_keys",
    "run",
]


@dataclass(frozen=True, kw_only=True)
class MarkPhotobleachRequest(Request):
    """End each molecule's analysis window at its photobleach, as **P** does (#1959).

    ``movie`` is the ``movie_id`` whose molecules are marked; ``None`` marks every molecule
    of ``project``. ``by`` is the curator the window edits are written for; ``None`` writes
    them for the project's default labeler, as a window edit of the application with no
    curator name does.
    """

    COMMAND: ClassVar[str] = "mark-photobleach"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    movie: str | None = None
    by: str | None = None


@dataclass(frozen=True)
class MarkPhotobleachResult:
    """The outcome of a ``mark-photobleach`` command.

    Attributes
    ----------
    project
        The project read and written.
    movie
        The ``movie_id`` the command acted on, or ``None`` for every movie.
    marked
        Each ``(molecule_key, (start, stop))`` whose window the command ended at its
        photobleach, in row order. ``(start, stop)`` is the window requested, as **P**
        requests it.
    skipped
        The keys whose window was already narrower than the trace, so left alone.
    not_found
        The keys with no photobleach step after the window's start, so left alone.
    """

    project: Path
    movie: str | None
    marked: tuple[tuple[str, tuple[int, int]], ...]
    skipped: tuple[str, ...]
    not_found: tuple[str, ...]

    @property
    def marked_keys(self) -> tuple[str, ...]:
        """The keys of [`marked`][], in the same order."""
        return tuple(key for key, _ in self.marked)


class MarkPhotobleachIncomplete(CommandFailed):
    """A window write failed after the command wrote some windows.

    ``written`` names the molecules whose window was written before the failure, so the
    caller can still take them back in one step.
    """

    def __init__(self, message: str, written: Sequence[str]) -> None:
        super().__init__(message)
        self.written = tuple(written)


def movie_molecule_keys(project_path: str | Path, movie: str | None) -> tuple[str, ...]:
    """Return the distinct ``molecule_key`` values of ``movie``'s rows, in row order.

    ``None`` gives the keys of every row. Read-only: these are the molecules a
    ``mark-photobleach`` of ``movie`` looks at.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.services.curation import _text  # noqa: PLC0415

    with h5py.File(Path(project_path), "r") as f:
        table = f["molecules"][TABLE]
        keys = [_text(k) for k in table.fields("molecule_key")[:]]
        movies = [_text(m) for m in table.fields("movie_id")[:]]
    chosen = (key for key, own in zip(keys, movies, strict=True) if movie in (None, own))
    return tuple(dict.fromkeys(chosen))


def mark_photobleach_held(
    project: Any,
    *,
    movie: str | None = None,
    by: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> MarkPhotobleachResult:
    """End each eligible molecule's window at its photobleach, under the held lock.

    ``project`` is a [`Project`][tether.project.core.Project] handle that already holds the
    project's lock, as the application's session does; [`run`][] takes the lock for the
    command line. ``write_guard``, when given, runs before each window write, so a lost
    session lock stops the writes.

    Raises [`RequestRefused`][] before any write for a ``movie`` with no molecule, a blank
    ``by`` and a project with no background-subtracted traces;
    [`MarkPhotobleachIncomplete`][] when a write fails after others were written.
    """
    from tether.services.curation import stored_rows, summed_bleach_frame  # noqa: PLC0415

    if by is not None and not by.strip():
        raise RequestRefused("a window edit needs the name of the curator (--by)")
    path = Path(project.path)
    try:
        keys = movie_molecule_keys(path, movie)
        rows = stored_rows(path, keys)
    except (OSError, KeyError, ValueError) as exc:
        raise CommandFailed(f"cannot read {path.name}: {exc}") from exc
    if not keys:
        where = f"of movie {movie!r} " if movie is not None else ""
        raise RequestRefused(f"no molecule {where}in {path.name}")
    by_key: dict[str, list[Any]] = {}
    for stored in rows:
        by_key.setdefault(stored.molecule_key, []).append(stored)

    planned: list[tuple[str, tuple[int, int]]] = []
    skipped: list[str] = []
    not_found: list[str] = []
    for key in keys:
        own = by_key[key]
        if any(m.window != m.frame_range for m in own):
            skipped.append(key)
            continue
        # The row **P** starts from when the list shows this molecule: its first row.
        first = own[0]
        try:
            bleach = summed_bleach_frame(path, first)
        except KeyError as exc:
            raise RequestRefused(str(exc).strip("'\"")) from None
        except (OSError, ValueError) as exc:
            raise CommandFailed(f"cannot read the traces of {key}: {exc}") from exc
        start, stop = first.window[0], first.frame_range[1]
        if bleach <= start or bleach >= stop:
            not_found.append(key)
            continue
        planned.append((key, (start, bleach)))

    labeler = {} if by is None else {"labeler": by}
    written: list[str] = []
    for key, (start, stop) in planned:
        try:
            if write_guard is not None:
                write_guard()
            project.set_analysis_window(key, start, stop, **labeler)
        except Exception as exc:  # noqa: BLE001 - report how far the command got
            done = len(written)
            raise MarkPhotobleachIncomplete(
                f"the window of {key} could not be written after {done} of {len(planned)}: {exc}",
                written,
            ) from exc
        written.append(key)
    return MarkPhotobleachResult(
        project=path,
        movie=movie,
        marked=tuple(planned),
        skipped=tuple(skipped),
        not_found=tuple(not_found),
    )


def run(request: MarkPhotobleachRequest) -> MarkPhotobleachResult:
    """Mark photobleach for every molecule, under the project's lock (``tether mark-photobleach``).

    Refuses a project that cannot be opened before any write; see
    [`mark_photobleach_held`][] for the rest.
    """
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    if request.by is not None and not request.by.strip():
        raise RequestRefused("a window edit needs the name of the curator (--by)")
    try:
        project = Project.open(request.project)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {request.project}: {exc}") from exc
    try:
        project.acquire_lock()
    except (LockError, OSError) as exc:
        raise CommandFailed(f"cannot take the lock of {request.project}: {exc}") from exc
    try:
        # Bind every write to the lock this command took: another writer can steal the
        # lock, edit a window and release it while the detector runs, and a write that
        # only checks for a foreign lock would then put the old plan over that edit.
        try:
            nonce = project._assert_held_lock()
        except (LockError, OSError) as exc:
            raise CommandFailed(f"lost the lock of {request.project}: {exc}") from exc

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        return mark_photobleach_held(project, movie=request.movie, by=request.by, write_guard=guard)
    finally:
        project.release_lock()
