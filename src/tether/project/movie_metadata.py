# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Movie metadata with its origin: frame time, pixel size, channel roles (#911).

A TIFF export often has no frame time, and a rate in s⁻¹ is only as good as the
frame interval behind it (§11.1). This module records, for each ``/movies`` row,
where three values came from: ``file`` (read from the movie's own metadata),
``user`` (typed in), or ``unknown``. A frame time is **verified** only when it
came from the file, or when the user confirms it in a separate action
([`confirm_frame_time`][]); giving a value never verifies it.

Storage is additive data: one attribute-only group ``/movies/metadata/<movie_id>``,
the same per-id child pattern as ``/conditions/categories``. The frozen
``/movies.frame_time`` field keeps its meaning (the file's ``finterval``, ``0.0``
when absent) and is never rewritten here; a user's value lives in the group. A
store without the group (written before #911, or by a writer that does not record
origins) reads with the rule [`read_movie_metadata`][] documents.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace
from pathlib import Path

ORIGIN_FILE = "file"
ORIGIN_USER = "user"
ORIGIN_UNKNOWN = "unknown"
ORIGINS = (ORIGIN_FILE, ORIGIN_USER, ORIGIN_UNKNOWN)

_GROUP = "metadata"

__all__ = [
    "ORIGINS",
    "ORIGIN_FILE",
    "ORIGIN_UNKNOWN",
    "ORIGIN_USER",
    "MovieMetadataRecord",
    "confirm_frame_time",
    "positive_value",
    "read_movie_metadata",
    "read_movie_metadata_each",
    "set_frame_time",
    "set_pixel_size",
    "update_movie_metadata",
    "write_metadata_record",
]


@dataclass(frozen=True)
class MovieMetadataRecord:
    """One movie's frame time, pixel size and channel roles, each with its origin.

    ``frame_time`` is seconds per frame and ``pixel_size_um`` micrometres per pixel;
    ``0.0`` means unknown for both, the convention of ``/movies.frame_time``. The
    channel roles' *value* is the ``donor_crop``/``acceptor_crop`` geometry of the
    ``/movies`` row; only its origin is recorded here.
    """

    movie_id: str
    frame_time: float = 0.0
    frame_time_origin: str = ORIGIN_UNKNOWN
    frame_time_verified: bool = False
    pixel_size_um: float = 0.0
    pixel_size_origin: str = ORIGIN_UNKNOWN
    channel_roles_origin: str = ORIGIN_UNKNOWN

    def __post_init__(self) -> None:
        """Refuse an origin outside ``ORIGINS`` and a verified unknown frame time."""
        for name in ("frame_time_origin", "pixel_size_origin", "channel_roles_origin"):
            if getattr(self, name) not in ORIGINS:
                raise ValueError(f"{name} must be one of {ORIGINS}, got {getattr(self, name)!r}")
        if self.frame_time_verified and self.frame_time <= 0.0:
            raise ValueError("an unknown frame time cannot be verified")

    def to_dict(self) -> dict[str, object]:
        """Return the record as a plain JSON-ready mapping."""
        return asdict(self)


def positive_value(value: float, name: str) -> float:
    """Return ``value`` as a float; `ValueError` unless finite and positive."""
    number = float(value)
    if not (math.isfinite(number) and number > 0.0):
        raise ValueError(f"{name} must be a finite positive number, got {value!r}")
    return number


def write_metadata_record(f: object, record: MovieMetadataRecord) -> None:
    """Write ``record`` into an open, writable store as ``/movies/metadata/<id>``."""
    movies = f["movies"]  # type: ignore[index]
    group = movies.require_group(_GROUP)
    node = group.require_group(record.movie_id)
    for key, value in record.to_dict().items():
        if key != "movie_id":
            node.attrs[key] = value


def _legacy_record(row: object) -> MovieMetadataRecord:
    """Build the record for a movie row with no stored origins.

    ``/movies.frame_time`` has only ever been filled from the movie's ImageJ
    ``finterval``, so a positive value is a file value (and so verified); ``0.0`` is
    unknown. Pixel size and channel roles were never recorded: unknown.
    """
    movie_id = _to_str(row["movie_id"])  # type: ignore[index]
    frame_time = float(row["frame_time"])  # type: ignore[index]
    if math.isfinite(frame_time) and frame_time > 0.0:
        return MovieMetadataRecord(movie_id, frame_time, ORIGIN_FILE, True)
    return MovieMetadataRecord(movie_id)


def _to_str(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _read_all(f: object, damaged: dict[str, str] | None = None) -> dict[str, MovieMetadataRecord]:
    """Read every ``/movies`` row's record; a damaged one raises, or is noted in ``damaged``."""
    movies = f["movies"]  # type: ignore[index]
    stored = movies.get(_GROUP, {})
    out: dict[str, MovieMetadataRecord] = {}
    for row in movies["table"][:]:
        movie_id = _to_str(row["movie_id"])
        if movie_id not in stored:
            out[movie_id] = _legacy_record(row)
            continue
        try:
            out[movie_id] = _stored_record(movie_id, stored[movie_id].attrs)
        except (KeyError, ValueError, TypeError, OSError) as exc:
            if damaged is None:
                raise
            damaged[movie_id] = f"{type(exc).__name__}: {exc}"
    return out


def _stored_record(movie_id: str, attrs: object) -> MovieMetadataRecord:
    return MovieMetadataRecord(
        movie_id=movie_id,
        frame_time=float(attrs["frame_time"]),  # type: ignore[index]
        frame_time_origin=_to_str(attrs["frame_time_origin"]),  # type: ignore[index]
        frame_time_verified=bool(attrs["frame_time_verified"]),  # type: ignore[index]
        pixel_size_um=float(attrs["pixel_size_um"]),  # type: ignore[index]
        pixel_size_origin=_to_str(attrs["pixel_size_origin"]),  # type: ignore[index]
        channel_roles_origin=_to_str(attrs["channel_roles_origin"]),  # type: ignore[index]
    )


def read_movie_metadata(path: str | Path) -> dict[str, MovieMetadataRecord]:
    """Return the metadata record of every ``/movies`` row, keyed by ``movie_id``.

    The file is opened read-only. A row without a stored record reads with the
    legacy rule: a positive ``/movies.frame_time`` has origin ``file`` and is
    verified, ``0.0`` is ``unknown``; pixel size and channel roles are ``unknown``.

    Parameters
    ----------
    path : str or pathlib.Path
        The ``.tether`` project to read.

    Returns
    -------
    dict of str to MovieMetadataRecord
        One [`MovieMetadataRecord`][] for each ``/movies`` row, in row order. Its
        ``frame_time`` is in seconds per frame and its ``pixel_size_um`` in
        micrometers per pixel; ``0.0`` means unknown.

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> import h5py
    >>> from tether.project.core import Project
    >>> from tether.project.movie_metadata import read_movie_metadata
    >>> project = Project.create(Path(tempfile.mkdtemp()) / "demo.tether")
    >>> with h5py.File(project.path, "r+") as f:  # one /movies row, as extraction writes it
    ...     table = f["movies/table"]
    ...     table.resize((1,))
    ...     row = table[0]
    ...     row["movie_id"] = "mov-1"
    ...     table[0] = row
    >>> records = read_movie_metadata(project.path)
    >>> sorted(records)
    ['mov-1']
    >>> records["mov-1"].frame_time, records["mov-1"].frame_time_origin
    (0.0, 'unknown')
    """
    import h5py  # noqa: PLC0415

    with h5py.File(Path(path), "r") as f:
        return _read_all(f)


def read_movie_metadata_each(
    path: str | Path,
) -> tuple[dict[str, MovieMetadataRecord], dict[str, str]]:
    """Read each movie's record on its own, so a damaged one costs only its own movie (#1612).

    [`read_movie_metadata`][] raises when any one stored record cannot be read (an
    attribute missing, an origin outside ``ORIGINS``). This reader keeps going: a damaged
    record is left out of the records and named, with its reason, in the second mapping.
    A record is never repaired or guessed; the file is opened read-only.

    Parameters
    ----------
    path : str or pathlib.Path
        The ``.tether`` project to read.

    Returns
    -------
    tuple of (dict of str to MovieMetadataRecord, dict of str to str)
        The readable records, keyed by ``movie_id`` in row order, as
        [`read_movie_metadata`][] returns them (``frame_time`` in seconds per frame,
        ``pixel_size_um`` in micrometers per pixel, ``0.0`` meaning unknown); and, for
        each damaged record, its ``movie_id`` and why it could not be read.

    Raises
    ------
    OSError
        The file cannot be opened.
    KeyError
        The store has no ``/movies`` table.
    UnicodeDecodeError
        A ``/movies`` row's ``movie_id`` is not valid UTF-8. That row names no movie to
        note the damage under, so it fails the whole read, as in
        [`read_movie_metadata`][] (#1661).

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> import h5py
    >>> from tether.project.core import Project
    >>> from tether.project.movie_metadata import read_movie_metadata_each
    >>> project = Project.create(Path(tempfile.mkdtemp()) / "demo.tether")
    >>> with h5py.File(project.path, "r+") as f:  # one /movies row with a damaged record
    ...     table = f["movies/table"]
    ...     table.resize((1,))
    ...     row = table[0]
    ...     row["movie_id"] = "mov-1"
    ...     table[0] = row
    ...     f["movies"].require_group("metadata/mov-1").attrs["frame_time"] = 0.05
    >>> records, damaged = read_movie_metadata_each(project.path)
    >>> records, sorted(damaged)
    ({}, ['mov-1'])
    """
    import h5py  # noqa: PLC0415

    damaged: dict[str, str] = {}
    with h5py.File(Path(path), "r") as f:
        records = _read_all(f, damaged)
    return records, damaged


def update_movie_metadata(
    path: str | Path,
    movie_id: str,
    *,
    frame_time: float | None = None,
    pixel_size_um: float | None = None,
    confirm_frame_time: bool = False,
) -> MovieMetadataRecord:
    """Apply a user's metadata changes to one movie.

    A given ``frame_time`` or ``pixel_size_um`` gets the origin ``user``, and a given
    frame time is never verified. ``confirm_frame_time`` verifies the frame time
    that the store holds when the file is opened, so it cannot be combined with
    ``frame_time``. The function checks the supplied values before opening the
    file. It checks the movie ID and stored frame time inside the read-write
    open. A validation error leaves the record untouched.

    Parameters
    ----------
    path : str or pathlib.Path
        The ``.tether`` project to change.
    movie_id : str
        The ``movie_id`` of the ``/movies`` row to change.
    frame_time : float or None, optional
        The frame time to record, in seconds per frame. It must be finite and
        greater than zero. The default, ``None``, leaves the frame time unchanged.
    pixel_size_um : float or None, optional
        The pixel size to record, in micrometers per pixel. It must be finite and
        greater than zero. The default, ``None``, leaves the pixel size unchanged.
    confirm_frame_time : bool, optional
        Mark the stored frame time as verified. The default is ``False``.

    Returns
    -------
    MovieMetadataRecord
        The record as written, with every requested change applied.

    Raises
    ------
    KeyError
        If no ``/movies`` row has ``movie_id``.
    ValueError
        If ``frame_time`` or ``pixel_size_um`` is not finite and positive, if
        ``confirm_frame_time`` is set and the movie has no frame time, or if
        ``frame_time`` is given and ``confirm_frame_time`` is set in one call.

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> import h5py
    >>> from tether.project.core import Project
    >>> from tether.project.movie_metadata import update_movie_metadata
    >>> project = Project.create(Path(tempfile.mkdtemp()) / "demo.tether")
    >>> with h5py.File(project.path, "r+") as f:  # one /movies row, as extraction writes it
    ...     table = f["movies/table"]
    ...     table.resize((1,))
    ...     row = table[0]
    ...     row["movie_id"] = "mov-1"
    ...     table[0] = row
    >>> record = update_movie_metadata(
    ...     project.path, "mov-1", frame_time=0.05, pixel_size_um=0.16)
    >>> record.frame_time, record.frame_time_origin, record.frame_time_verified
    (0.05, 'user', False)
    >>> record.pixel_size_um, record.pixel_size_origin
    (0.16, 'user')
    >>> update_movie_metadata(project.path, "mov-1", confirm_frame_time=True).frame_time_verified
    True
    """
    import h5py  # noqa: PLC0415

    if confirm_frame_time and frame_time is not None:
        raise ValueError("confirming a frame time is a separate action from giving one")
    changes: dict[str, object] = {}
    if frame_time is not None:
        changes.update(
            frame_time=positive_value(frame_time, "frame time"),
            frame_time_origin=ORIGIN_USER,
            frame_time_verified=False,
        )
    if pixel_size_um is not None:
        changes.update(
            pixel_size_um=positive_value(pixel_size_um, "pixel size"),
            pixel_size_origin=ORIGIN_USER,
        )
    with h5py.File(Path(path), "r+") as f:
        records = _read_all(f)
        if movie_id not in records:
            raise KeyError(f"no /movies row with movie_id {movie_id!r}")
        record = records[movie_id]
        if confirm_frame_time:
            if record.frame_time <= 0.0:
                raise ValueError(f"movie {movie_id!r} has no frame time to confirm; give one first")
            changes["frame_time_verified"] = True
        record = replace(record, **changes)
        write_metadata_record(f, record)
    return record


def set_frame_time(path: str | Path, movie_id: str, seconds: float) -> MovieMetadataRecord:
    """Record a frame time that the user gives, with origin ``user`` and **not** verified.

    The value replaces any earlier one, a file value included, and clears the
    verified flag: only [`confirm_frame_time`][] verifies a user's value.

    Parameters
    ----------
    path : str or pathlib.Path
        The ``.tether`` project to change.
    movie_id : str
        The ``movie_id`` of the ``/movies`` row to change.
    seconds : float
        The frame time, in seconds per frame. It must be finite and greater than
        zero.

    Returns
    -------
    MovieMetadataRecord
        The record as written.

    Raises
    ------
    KeyError
        If no ``/movies`` row has ``movie_id``.
    ValueError
        If ``seconds`` is not finite and positive.

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> import h5py
    >>> from tether.project.core import Project
    >>> from tether.project.movie_metadata import set_frame_time
    >>> project = Project.create(Path(tempfile.mkdtemp()) / "demo.tether")
    >>> with h5py.File(project.path, "r+") as f:  # one /movies row, as extraction writes it
    ...     table = f["movies/table"]
    ...     table.resize((1,))
    ...     row = table[0]
    ...     row["movie_id"] = "mov-1"
    ...     table[0] = row
    >>> record = set_frame_time(project.path, "mov-1", 0.05)
    >>> record.frame_time, record.frame_time_origin, record.frame_time_verified
    (0.05, 'user', False)
    """
    return update_movie_metadata(path, movie_id, frame_time=seconds)


def confirm_frame_time(path: str | Path, movie_id: str) -> MovieMetadataRecord:
    """Mark a movie's frame time as verified by the user, the separate action.

    Parameters
    ----------
    path : str or pathlib.Path
        The ``.tether`` project to change.
    movie_id : str
        The ``movie_id`` of the ``/movies`` row to change.

    Returns
    -------
    MovieMetadataRecord
        The record as written, with ``frame_time_verified`` set to ``True``.

    Raises
    ------
    KeyError
        If no ``/movies`` row has ``movie_id``.
    ValueError
        If the movie has no frame time to confirm (its frame time is ``0.0``).

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> import h5py
    >>> from tether.project.core import Project
    >>> from tether.project.movie_metadata import confirm_frame_time, set_frame_time
    >>> project = Project.create(Path(tempfile.mkdtemp()) / "demo.tether")
    >>> with h5py.File(project.path, "r+") as f:  # one /movies row, as extraction writes it
    ...     table = f["movies/table"]
    ...     table.resize((1,))
    ...     row = table[0]
    ...     row["movie_id"] = "mov-1"
    ...     table[0] = row
    >>> record = set_frame_time(project.path, "mov-1", 0.05)
    >>> confirm_frame_time(project.path, "mov-1").frame_time_verified
    True
    """
    return update_movie_metadata(path, movie_id, confirm_frame_time=True)


def set_pixel_size(path: str | Path, movie_id: str, micrometres: float) -> MovieMetadataRecord:
    """Record a pixel size that the user gives, with origin ``user``.

    Parameters
    ----------
    path : str or pathlib.Path
        The ``.tether`` project to change.
    movie_id : str
        The ``movie_id`` of the ``/movies`` row to change.
    micrometres : float
        The pixel size, in micrometers per pixel. It must be finite and greater
        than zero.

    Returns
    -------
    MovieMetadataRecord
        The record as written.

    Raises
    ------
    KeyError
        If no ``/movies`` row has ``movie_id``.
    ValueError
        If ``micrometres`` is not finite and positive.

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> import h5py
    >>> from tether.project.core import Project
    >>> from tether.project.movie_metadata import set_pixel_size
    >>> project = Project.create(Path(tempfile.mkdtemp()) / "demo.tether")
    >>> with h5py.File(project.path, "r+") as f:  # one /movies row, as extraction writes it
    ...     table = f["movies/table"]
    ...     table.resize((1,))
    ...     row = table[0]
    ...     row["movie_id"] = "mov-1"
    ...     table[0] = row
    >>> record = set_pixel_size(project.path, "mov-1", 0.16)
    >>> record.pixel_size_um, record.pixel_size_origin
    (0.16, 'user')
    """
    return update_movie_metadata(path, movie_id, pixel_size_um=micrometres)
