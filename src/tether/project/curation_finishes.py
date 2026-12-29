# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The record that the curation of a movie is finished, and what happens to its undecided molecules.

**Finish curation** in the application and ``tether finish-curation`` say that the curation of
one movie is finished for now (#1927, PRD §7.13 FR-WORKFLOW-2/3, ADR-0171). When undecided
molecules remain, the finish records an *undecided rule*: leave them out of idealization and
plots, or keep them. This module stores the record and reads it:

* [`finish_curation`][] appends one ``finish`` row for a movie: the rule, the accepted,
  rejected and undecided counts, the SHA-256 of the movie's curation labels at that moment,
  who finished (a person or a recipe policy, ADR-0102 §4) and when.
  [`reopen_curation`][] appends a ``reopen`` row.
* [`finishes_in_force`][] returns the finish in force of each movie. A finish is in force while
  it is the last row of its movie **and** the movie's labels are still the ones it was
  recorded on: a later accept, reject or clear of one of the movie's molecules returns the
  movie to curation, with no write, as **Reopen curation** does with one.
* [`undecided_rule_of`][] is the rule a molecule set follows: which undecided molecules are
  left out and which are kept, with the words each plot and each idealization scope line
  states ([`UndecidedRule.text`][]).

**Stored, never changed.** ``/settings/curation_finishes`` is a lazily created, append-only
compound dataset under the frozen ``/settings`` container (ADR-0126), as
``/settings/review_snapshots`` is, so ``SCHEMA_VERSION`` does not change, a project without it
has no finish, and an older Tether reads the project as before. Its ``by`` and ``actor``
columns are the ones an anonymized export aliases for a person. The single-writer lock must
be held through the [`Project`][tether.project.core.Project] handle; a read takes no lock.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from tether.project.core import Project
    from tether.project.correction_states import Actor

__all__ = [
    "FINISHES_DTYPE",
    "CurationFinish",
    "FinishEvent",
    "MovieCuration",
    "Undecided",
    "UndecidedRule",
    "finish_curation",
    "finishes_in_force",
    "movie_curation",
    "read_curation_finishes",
    "reopen_curation",
    "undecided_rule_of",
]

_SETTINGS = "settings"
_MOLECULES = "molecules"
_DATASET = "curation_finishes"
_WRITE_LOCK = threading.Lock()


def _str() -> object:
    import h5py  # noqa: PLC0415

    return h5py.string_dtype(encoding="utf-8")


#: The row layout of ``/settings/curation_finishes``.
FINISHES_DTYPE = np.dtype(
    [
        ("number", "<i8"),
        ("movie_id", _str()),
        ("event", _str()),
        ("undecided", _str()),
        ("n_accepted", "<i8"),
        ("n_rejected", "<i8"),
        ("n_undecided", "<i8"),
        ("labels_sha256", _str()),
        ("by", _str()),
        ("actor", _str()),
        ("timestamp", _str()),
        ("app_version", _str()),
    ]
)


class FinishEvent(StrEnum):
    """What a row records. The value is the stored text."""

    FINISH = "finish"
    REOPEN = "reopen"


class Undecided(StrEnum):
    """What a finish does with the movie's undecided molecules. The value is the stored text."""

    #: Leave them out of idealization and plots.
    LEAVE_OUT = "leave_out"
    #: Keep them in idealization and plots.
    KEEP = "keep"
    #: No molecule was undecided at the finish (and a ``reopen`` row).
    NONE = "none"


@dataclass(frozen=True)
class CurationFinish:
    """One stored row of ``/settings/curation_finishes``."""

    #: The number of the row in the project: 1, 2, …
    number: int
    movie_id: str
    event: FinishEvent
    undecided: Undecided
    n_accepted: int
    n_rejected: int
    n_undecided: int
    #: The SHA-256 of the movie's curation labels when the row was written.
    labels_sha256: str
    #: Who finished or reopened: a person or a recipe policy (ADR-0102 §4).
    by: Actor
    #: When, an ISO-8601 UTC time.
    at: str
    app_version: str


@dataclass(frozen=True)
class MovieCuration:
    """The curation of one movie now: its counts, the SHA-256 of its labels and its keys."""

    movie_id: str
    n_accepted: int
    n_rejected: int
    n_undecided: int
    labels_sha256: str
    #: The ``molecule_key`` of each undecided row, in store order, once each. A key that an
    #: accepted or rejected row also holds (§7.10) is not one: a selection by key cannot leave
    #: out the undecided row without the decided one, so the key follows the decided row.
    undecided_keys: tuple[str, ...]


@dataclass(frozen=True)
class UndecidedRule:
    """The rule a set of molecules follows for its undecided molecules (a read).

    ``left_out`` and ``kept`` are the undecided molecules of the set whose movie has a finish
    in force that leaves them out or keeps them; ``open`` those of a movie whose curation is
    not finished. [`text`][] says it in words.
    """

    left_out: frozenset[str]
    kept: frozenset[str]
    open: frozenset[str]

    def within(self, keys: Iterable[str]) -> UndecidedRule:
        """Return the rule of the molecules ``keys`` of the same set, with no second read."""
        wanted = frozenset(keys)
        return UndecidedRule(self.left_out & wanted, self.kept & wanted, self.open & wanted)

    @property
    def finished(self) -> bool:
        """Whether every undecided molecule of the set is under a finish in force."""
        return not self.open

    def text(self, *, undecided_join: bool, include_rejected: bool = False) -> str:
        """Return the rule in words.

        ``undecided_join`` says whether the reader takes undecided molecules at all when no
        finish says otherwise: the **All molecules** layer does, the idealization of the
        application does not. ``include_rejected`` says that the reader also takes the
        rejected molecules (an Analyze layer while **Leave rejected molecules out of analysis**
        is off). Examples:
        ``"accepted only; 25 undecided left out"``, ``"accepted and undecided; 25 undecided
        kept"`` and ``"accepted and rejected; 25 undecided left out"``.
        """
        parts: list[str] = []
        if self.kept:
            parts.append(f"{len(self.kept)} undecided kept")
        if self.left_out:
            parts.append(f"{len(self.left_out)} undecided left out")
        if self.open:
            verb = "included" if undecided_join else "left out"
            parts.append(f"{len(self.open)} undecided {verb} (curation not finished)")
        if not parts:
            return "no undecided molecule"
        joined = bool(self.kept) or (bool(self.open) and undecided_join)
        taken = ["accepted"] + (["rejected"] if include_rejected else [])
        taken += ["undecided"] if joined else []
        head = f"{taken[0]} only" if len(taken) == 1 else f"{', '.join(taken[:-1])} and {taken[-1]}"
        return f"{head}; " + "; ".join(parts)


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _sha256(document: object) -> str:
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _curation_of(table: np.ndarray) -> dict[str, MovieCuration]:
    """Return the [`MovieCuration`][] of each movie of the ``/molecules`` rows ``table``."""
    rows: dict[str, list[tuple[str, int]]] = {}
    undecided: dict[str, dict[str, None]] = {}
    decided: set[str] = set()
    for r in table:
        movie = _text(r["movie_id"])
        label = int(r["curation_label"])
        rows.setdefault(movie, []).append((_text(r["molecule_id"]), label))
        keys = undecided.setdefault(movie, {})
        if label == 0:
            keys[_text(r["molecule_key"])] = None
        else:
            decided.add(_text(r["molecule_key"]))
    out: dict[str, MovieCuration] = {}
    for movie, pairs in rows.items():
        labels = [label for _, label in pairs]
        out[movie] = MovieCuration(
            movie_id=movie,
            n_accepted=sum(1 for v in labels if v > 0),
            n_rejected=sum(1 for v in labels if v < 0),
            n_undecided=sum(1 for v in labels if v == 0),
            labels_sha256=_sha256(sorted([m, v] for m, v in pairs)),
            undecided_keys=tuple(k for k in undecided[movie] if k not in decided),
        )
    return out


def _table(f: object) -> np.ndarray:
    from tether.io.schema import TABLE  # noqa: PLC0415

    molecules = f.get(_MOLECULES)  # type: ignore[attr-defined]
    if molecules is None or TABLE not in molecules:
        fields = ("movie_id", "molecule_id", "molecule_key")
        return np.zeros(0, dtype=[*((name, "O") for name in fields), ("curation_label", "<i4")])
    return molecules[TABLE][()]


def _rows(f: object) -> np.ndarray:
    settings = f.get(_SETTINGS)  # type: ignore[attr-defined]
    if settings is None or _DATASET not in settings:
        return np.zeros(0, dtype=FINISHES_DTYPE)
    return settings[_DATASET][()]


def _finish(row: np.void) -> CurationFinish:
    from tether.project.correction_states import Actor  # noqa: PLC0415

    return CurationFinish(
        number=int(row["number"]),
        movie_id=_text(row["movie_id"]),
        event=FinishEvent(_text(row["event"])),
        undecided=Undecided(_text(row["undecided"])),
        n_accepted=int(row["n_accepted"]),
        n_rejected=int(row["n_rejected"]),
        n_undecided=int(row["n_undecided"]),
        labels_sha256=_text(row["labels_sha256"]),
        by=Actor(_text(row["by"]), _text(row["actor"])),
        at=_text(row["timestamp"]),
        app_version=_text(row["app_version"]),
    )


def _read(path: str | Path) -> tuple[list[CurationFinish], dict[str, MovieCuration]]:
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        rows = _rows(f)
        curation = _curation_of(_table(f))
    return [_finish(r) for r in rows], curation


def _in_force(
    finishes: Iterable[CurationFinish], curation: dict[str, MovieCuration]
) -> dict[str, CurationFinish]:
    last: dict[str, CurationFinish] = {}
    for finish in finishes:
        last[finish.movie_id] = finish
    return {
        movie: finish
        for movie, finish in last.items()
        if finish.event is FinishEvent.FINISH
        and movie in curation
        and curation[movie].labels_sha256 == finish.labels_sha256
    }


def read_curation_finishes(path: str | Path) -> list[CurationFinish]:
    """Return every stored row of the project at ``path``, oldest first (a read, no lock)."""
    return _read(path)[0]


def movie_curation(path: str | Path) -> dict[str, MovieCuration]:
    """Return the [`MovieCuration`][] of each movie of the project at ``path`` (a read)."""
    return _read(path)[1]


def finishes_in_force(path: str | Path) -> dict[str, CurationFinish]:
    """Return the finish in force of each movie of the project at ``path`` (a read, no lock).

    A movie's finish is in force while its last row is a ``finish`` and the movie's labels
    are those it was recorded on. A movie with no finish in force is in curation.
    """
    return _in_force(*_read(path))


def undecided_rule_of(path: str | Path, keys: Iterable[str] | None = None) -> UndecidedRule:
    """Return the [`UndecidedRule`][] of the molecules ``keys`` of the project at ``path``.

    ``keys`` are ``molecule_key`` values; ``None`` means every molecule of the project. Only
    the undecided molecules among them are sorted into left out, kept and open.
    """
    finishes, curation = _read(path)
    in_force = _in_force(finishes, curation)
    wanted = None if keys is None else set(keys)
    left_out: set[str] = set()
    kept: set[str] = set()
    still_open: set[str] = set()
    for movie, state in curation.items():
        finish = in_force.get(movie)
        for key in state.undecided_keys:
            if wanted is not None and key not in wanted:
                continue
            if finish is None or finish.undecided is Undecided.NONE:
                still_open.add(key)
            elif finish.undecided is Undecided.LEAVE_OUT:
                left_out.add(key)
            else:
                kept.add(key)
    return UndecidedRule(frozenset(left_out), frozenset(kept), frozenset(still_open))


def _held_nonce(project: Project) -> str:
    from tether.project.correction_states import _held_nonce as held  # noqa: PLC0415

    return held(project)


def _write(
    project: Project,
    movie_id: str,
    event: FinishEvent,
    undecided: Undecided | None,
    actor: Actor,
    write_guard: Callable[[], None] | None,
) -> CurationFinish:
    import h5py  # noqa: PLC0415

    from tether.project import lock  # noqa: PLC0415

    with _WRITE_LOCK:
        epoch = _held_nonce(project)
        if write_guard is not None:
            write_guard()
        with h5py.File(project.path, "r+") as f:
            if _held_nonce(project) != epoch:
                raise lock.LockedError(lock.read_lock(project.path), path=project.lock_path)
            curation = _curation_of(_table(f))
            state = curation.get(movie_id)
            if state is None:
                known = ", ".join(sorted(curation)) or "none"
                raise ValueError(f"no movie {movie_id!r} has molecules (known: {known})")
            rows = [_finish(r) for r in _rows(f)]
            in_force = _in_force(rows, curation).get(movie_id)
            if event is FinishEvent.FINISH:
                if state.n_undecided == 0:
                    undecided = Undecided.NONE
                elif undecided is None or undecided is Undecided.NONE:
                    raise ValueError(
                        f"{state.n_undecided} molecules are undecided: say whether to leave "
                        "them out of idealization and plots or keep them"
                    )
                if in_force is not None and in_force.undecided is undecided:
                    return in_force  # sent again: nothing changes
            else:
                if in_force is None:
                    raise ValueError("the curation of this movie is not finished")
                undecided = Undecided.NONE
            row = {
                "number": len(rows) + 1,
                "movie_id": movie_id,
                "event": event.value,
                "undecided": undecided.value,
                "n_accepted": state.n_accepted,
                "n_rejected": state.n_rejected,
                "n_undecided": state.n_undecided,
                "labels_sha256": state.labels_sha256,
                "by": actor.by,
                "actor": actor.name,
                "timestamp": datetime.now(UTC).isoformat(timespec="microseconds"),
                "app_version": _app_version(),
            }
            block = _append(f, row)
    return _finish(block[0])


def finish_curation(
    project: Project,
    movie_id: str,
    undecided: Undecided | None,
    actor: Actor,
    *,
    write_guard: Callable[[], None] | None = None,
) -> CurationFinish:
    """Record that the curation of the movie ``movie_id`` of ``project`` is finished.

    With undecided molecules, ``undecided`` must be [`Undecided.LEAVE_OUT`][] or
    [`Undecided.KEEP`][]; with none, it is ignored and the row records
    [`Undecided.NONE`][]. Sent again while the same finish is in force, it writes nothing
    and returns that finish. ``write_guard`` is the caller's check of its lock.

    Raises
    ------
    ValueError
        For a movie with no molecules, or undecided molecules and no rule: nothing is written.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock.
    """
    return _write(project, movie_id, FinishEvent.FINISH, undecided, actor, write_guard)


def reopen_curation(
    project: Project,
    movie_id: str,
    actor: Actor,
    *,
    write_guard: Callable[[], None] | None = None,
) -> CurationFinish:
    """Return the movie ``movie_id`` of ``project`` to curation: append a ``reopen`` row.

    Raises ``ValueError`` when the movie has no finish in force (nothing to reopen), and
    [`LockedError`][tether.project.lock.LockedError] without the writer lock.
    """
    return _write(project, movie_id, FinishEvent.REOPEN, None, actor, write_guard)


def _append(f: object, row: dict[str, object]) -> np.ndarray:
    """Append one row to ``/settings/curation_finishes`` of the open file, created on first use."""
    block = np.zeros(1, dtype=FINISHES_DTYPE)
    for name in FINISHES_DTYPE.names or ():
        block[name][0] = row[name]
    settings = f[_SETTINGS]  # type: ignore[index]
    if _DATASET not in settings:
        settings.create_dataset(_DATASET, shape=(0,), maxshape=(None,), dtype=FINISHES_DTYPE)
    ds = settings[_DATASET]
    n0 = ds.shape[0]
    ds.resize((n0 + 1,))
    try:
        ds[n0:] = block
    except BaseException:
        ds.resize((n0,))
        raise
    return block


def _app_version() -> str:
    from tether.io.schema import _app_version as version  # noqa: PLC0415

    return version()
