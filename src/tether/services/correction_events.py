# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Three person events of G03: the end of the initial curation, and the way back (#2760, #1840).

**The end of the initial curation.** A project with no stored factor starts in APPARENT_REVIEW,
and *finish initial curation* is the only edge out of it (to BLEEDTHROUGH_REQUIRED). ``tether
correct finish-initial-curation PROJECT`` and [`finish_initial_curation`][] send it for the whole
project. It cannot be undone, and it also ends the curation of each movie with no finish record
of its own (ADR-0171). So while molecules are undecided ([`initial_curation_undecided`][]) the
caller must allow it: the command has an option, and the application asks. Undecided molecules
stay undecided. The record of **Finish curation** for one movie
([`tether.services.curation_finish`][]) is another one, and it sends no event.

**The way back from a stale correction version.** A re-extraction made while the project is in
CALIBRATION_APPROVED marks the approved ``factor_version`` stale and leaves the state where it
is, because G03's only edge out of
CALIBRATION_APPROVED is *apply correction version* (#1796). The way back is to apply the
version, send *calibration evidence changes* (CORRECTED_REVIEW to CALIBRATION_STALE), send
*calculate again* (CALIBRATION_STALE to GAMMA_REVIEW, or to BLEEDTHROUGH_REQUIRED while a
bleedthrough factor is missing), then approve a new version and apply it. This module holds
the two middle steps:

* ``tether calibration-changed PROJECT`` and [`send_calibration_changed`][] send
  *calibration evidence changes*. [`calibration_changed_refusal`][] allows it only in
  CORRECTED_REVIEW while a version the review depends on is stale, the case in which
  *finish review* refuses ("a dependency of the review is stale"). Every other change of the
  calibration evidence sends this event by itself.
* ``tether calculate-again PROJECT`` and [`recalculate`][] send *calculate again*, which
  [`calculate_again`][tether.project.leakage_factors.calculate_again] guards with the
  bleedthrough record. [`calculate_again_refusal`][] allows it only in CALIBRATION_STALE.

Each event is sent by a person, ``by`` (``None`` reads it as the ``labeler`` of a curation
label is), and a recipe step may not send it (ADR-0102 §4). The refusals are reads with no
lock, so a disabled control says why (#898). G03's transitions and guards are unchanged:
these are routes to three of its edges, not new ones. The application calls the commands
with the [`Project`][tether.project.core.Project] it holds the lock through, and none
takes or releases that lock. The commands import the core only when they run (ADR-0100).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable
    from os import PathLike

    from tether.project.core import Project
    from tether.project.correction_states import Actor, CorrectionStatus

__all__ = [
    "CALCULATE_AGAIN",
    "CALIBRATION_CHANGED",
    "FINISH_INITIAL_CURATION",
    "CalculateAgainRequest",
    "CalculateAgainResult",
    "CalibrationChangedRequest",
    "CalibrationChangedResult",
    "FinishInitialCurationRequest",
    "FinishInitialCurationResult",
    "UndecidedCount",
    "calculate_again_refusal",
    "calibration_changed_refusal",
    "finish_initial_curation",
    "finish_initial_curation_refusal",
    "initial_curation_undecided",
    "recalculate",
    "review_stale_dependency",
    "run_calculate_again",
    "run_calibration_changed",
    "run_finish_initial_curation",
    "send_calibration_changed",
]

#: The command that sends *calibration evidence changes*.
CALIBRATION_CHANGED = "calibration-changed"
#: The command that sends *calculate again*.
CALCULATE_AGAIN = "calculate-again"
#: The command that sends *finish initial curation*.
FINISH_INITIAL_CURATION = "correct finish-initial-curation"


@dataclasses.dataclass(frozen=True)
class UndecidedCount:
    """The undecided molecules of the movies still in curation, and the number of those movies."""

    molecules: int
    movies: int

    @property
    def text(self) -> str:
        """The count in words, for example ``"12 molecules in 2 movies are undecided"``."""
        one = self.molecules == 1
        return (
            f"{self.molecules} {'molecule' if one else 'molecules'} in {self.movies} "
            f"{'movie' if self.movies == 1 else 'movies'} {'is' if one else 'are'} undecided"
        )


@dataclasses.dataclass(frozen=True, kw_only=True)
class FinishInitialCurationRequest(Request):
    """Send *finish initial curation* to ``project``, by the person ``by``.

    ``allow_undecided`` sends it while molecules are undecided; without it the command then
    refuses. ``by`` is the person's name (``None``: the
    [`default_labeler`][tether.project.labels.default_labeler]).
    """

    COMMAND: ClassVar[str] = FINISH_INITIAL_CURATION
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    allow_undecided: bool = False
    by: str | None = None


@dataclasses.dataclass(frozen=True)
class FinishInitialCurationResult:
    """The outcome of ``correct finish-initial-curation``.

    ``state`` is the new correction state by name (BLEEDTHROUGH_REQUIRED), ``by`` the person
    the transition records, and ``undecided`` the count that was undecided when it was sent.
    """

    project: Path
    state: str
    by: str
    undecided: UndecidedCount


@dataclasses.dataclass(frozen=True, kw_only=True)
class CalibrationChangedRequest(Request):
    """Send *calibration evidence changes* to ``project``, by the person ``by``.

    ``by`` is the person's name (``None``: the
    [`default_labeler`][tether.project.labels.default_labeler]).
    """

    COMMAND: ClassVar[str] = CALIBRATION_CHANGED
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    by: str | None = None


@dataclasses.dataclass(frozen=True)
class CalibrationChangedResult:
    """The outcome of ``calibration-changed``: the project, its new state and why.

    ``state`` is the correction state by name (CALIBRATION_STALE), and ``reason`` the stale
    version the transition records as its note.
    """

    project: Path
    state: str
    reason: str


@dataclasses.dataclass(frozen=True, kw_only=True)
class CalculateAgainRequest(Request):
    """Send *calculate again* to ``project``, by the person ``by``.

    ``by`` is the person's name (``None``: the
    [`default_labeler`][tether.project.labels.default_labeler]).
    """

    COMMAND: ClassVar[str] = CALCULATE_AGAIN
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    by: str | None = None


@dataclasses.dataclass(frozen=True)
class CalculateAgainResult:
    """The outcome of ``calculate-again``: the project, its new state and the guard's note.

    ``state`` is GAMMA_REVIEW, or BLEEDTHROUGH_REQUIRED while a bleedthrough factor is
    missing or not confirmed; ``note`` names each confirmed version or each missing factor.
    """

    project: Path
    state: str
    note: str


def initial_curation_undecided(path: str | PathLike[str]) -> UndecidedCount:
    """Return how many molecules are undecided, in how many movies still in curation (a read).

    The movies are those that ``tether status`` counts as still in curation before the event:
    a movie with an undecided molecule and no finish of its own in force (ADR-0171).
    """
    from tether.project.curation_finishes import (  # noqa: PLC0415
        finishes_in_force,
        movie_curation,
    )

    finished = finishes_in_force(path)
    counts = [
        state.n_undecided
        for movie, state in movie_curation(path).items()
        if state.n_undecided and movie not in finished
    ]
    return UndecidedCount(molecules=sum(counts), movies=len(counts))


def finish_initial_curation_refusal(path: str | PathLike[str]) -> str | None:
    """Return why *finish initial curation* may not be sent now, else ``None`` (a read, no lock).

    It needs the correction state APPARENT_REVIEW and a molecule: with none, there was no
    curation to finish, and the event would also end the curation of the movies extracted
    later. Undecided molecules are not a refusal here: the caller asks, or gives the option.
    The text completes "… because …".
    """
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415
    from tether.project.curation_finishes import movie_curation  # noqa: PLC0415

    state = read_correction_state(path).state.value
    if state != "APPARENT_REVIEW":
        return (
            f"the correction state is {state}, and the initial curation is finished in "
            "APPARENT_REVIEW"
        )
    if not movie_curation(path):
        return "the project has no molecules yet, so there is no curation to finish"
    return None


def _undecided_refusal(path: str | PathLike[str]) -> str | None:
    """Return why the command needs ``--allow-undecided`` now, else ``None`` (a read)."""
    undecided = initial_curation_undecided(path)
    if not undecided.molecules:
        return None
    return (
        f"{undecided.text}, and this step cannot be undone. Accept or reject them first, or "
        "give --allow-undecided to leave them undecided"
    )


def _stale_reason(path: str | PathLike[str]) -> tuple[str, str | None]:
    """Return the state's name and the stale dependency of the review, or ``None`` (a read)."""
    from tether.project import correction_states as cs  # noqa: PLC0415

    status, rows = cs._snapshot(path, cs.PROJECT_SCOPE)
    ok, why = cs._dependencies_current(Path(path), rows)
    return status.state.value, None if ok else why


def review_stale_dependency(path: str | PathLike[str]) -> str | None:
    """Return the stale dependency of the review in CORRECTED_REVIEW, else ``None``.

    A read with no lock: the stale version for which *finish review* refuses ("factor_version
    '1' is stale (…)"), and so the reason [`calibration_changed_refusal`][] allows the event.
    In any other state it is ``None``.
    """
    state, why = _stale_reason(path)
    return why if state == "CORRECTED_REVIEW" else None


def calibration_changed_refusal(path: str | PathLike[str]) -> str | None:
    """Return why *calibration evidence changes* may not be sent now, else ``None``.

    A read with no lock. It needs the correction state CORRECTED_REVIEW and a stale mark on
    the factor version the last approval froze or on the correction version applied since:
    the stale dependency for which *finish review* refuses. The text completes
    "… because …".
    """
    state, why = _stale_reason(path)
    if state != "CORRECTED_REVIEW":
        return (
            f"the correction state is {state}, and calibration evidence changes is sent in "
            "CORRECTED_REVIEW"
        )
    if why is None:
        return (
            "no version that the review depends on is stale, so the calibration evidence did "
            "not change"
        )
    return None


def calculate_again_refusal(path: str | PathLike[str]) -> str | None:
    """Return why *calculate again* may not be sent now, else ``None`` (a read, no lock).

    It needs the correction state CALIBRATION_STALE. The text completes "… because …".
    """
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415

    state = read_correction_state(path).state.value
    if state != "CALIBRATION_STALE":
        return (
            f"the correction state is {state}, and the factors are calculated again in "
            "CALIBRATION_STALE"
        )
    return None


def finish_initial_curation(
    project: Project,
    *,
    allow_undecided: bool = False,
    by: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> FinishInitialCurationResult:
    """Send *finish initial curation* by the person ``by``, and return the outcome.

    [`finish_initial_curation_refusal`][], read under the transition lock of the project, must
    pass, and no molecule may be undecided unless ``allow_undecided``. Else this raises
    [`RequestRefused`][tether.services.base.RequestRefused] and writes nothing. The
    transition's note holds the undecided count; no label changes. ``write_guard`` is the
    caller's check of its lock, run just before the write. Raises
    [`CommandFailed`][tether.services.base.CommandFailed] when the store refuses the write
    or the lock is not this writer's.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    actor = _person(by)
    with cs._transition_lock(project.path):
        refusal = finish_initial_curation_refusal(project.path)
        if refusal is None and not allow_undecided:
            refusal = _undecided_refusal(project.path)
        if refusal is not None:
            raise RequestRefused(f"{_NOT_FINISHED}: {refusal}")
        undecided = initial_curation_undecided(project.path)
        try:
            if write_guard is not None:
                write_guard()
            status = cs.send_event(
                project,
                cs.CorrectionEvent.FINISH_INITIAL_CURATION,
                actor,
                note=undecided.text if undecided.molecules else "",
            )
        except (LockError, OSError, ValueError) as exc:
            raise CommandFailed(str(exc)) from exc
    return FinishInitialCurationResult(
        project=project.path, state=status.state.value, by=actor.name, undecided=undecided
    )


def send_calibration_changed(
    project: Project,
    *,
    by: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> CalibrationChangedResult:
    """Send *calibration evidence changes* by the person ``by``, and return the outcome.

    [`calibration_changed_refusal`][], read under the transition lock of the project, must
    pass, or this raises [`RequestRefused`][tether.services.base.RequestRefused] and writes
    nothing. The transition's note is the stale version. ``write_guard`` is the caller's
    check of its lock, run just before the write. Raises
    [`CommandFailed`][tether.services.base.CommandFailed] when the store refuses the write
    or the lock is not this writer's.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    actor = _person(by)
    with cs._transition_lock(project.path):
        refusal = calibration_changed_refusal(project.path)
        if refusal is not None:
            raise RequestRefused(f"calibration evidence changes cannot be sent: {refusal}")
        _, why = _stale_reason(project.path)
        reason = why or ""
        try:
            if write_guard is not None:
                write_guard()
            status = cs.send_event(
                project,
                cs.CorrectionEvent.CALIBRATION_EVIDENCE_CHANGES,
                actor,
                note=f"a dependency of the review is stale: {reason}",
            )
        except (LockError, OSError, ValueError) as exc:
            raise CommandFailed(str(exc)) from exc
    return CalibrationChangedResult(project=project.path, state=status.state.value, reason=reason)


def recalculate(
    project: Project,
    *,
    by: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> CalculateAgainResult:
    """Send *calculate again* by the person ``by``, and return the outcome.

    [`calculate_again_refusal`][], read under the transition lock of the project, must
    pass, or this raises [`RequestRefused`][tether.services.base.RequestRefused] and writes
    nothing. Then it is [`calculate_again`][tether.project.leakage_factors.calculate_again]:
    the state becomes GAMMA_REVIEW, or BLEEDTHROUGH_REQUIRED while a bleedthrough factor is
    missing or not confirmed. ``write_guard`` is the caller's check of its lock, run just
    before the write. Raises [`CommandFailed`][tether.services.base.CommandFailed] when the
    store refuses the write or the lock is not this writer's.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project.leakage_factors import calculate_again  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    actor = _person(by)
    with cs._transition_lock(project.path):
        refusal = calculate_again_refusal(project.path)
        if refusal is not None:
            raise RequestRefused(f"the factors cannot be calculated again: {refusal}")
        try:
            if write_guard is not None:
                write_guard()
            status = calculate_again(project, actor)
        except (LockError, OSError, ValueError) as exc:
            raise CommandFailed(str(exc)) from exc
    return CalculateAgainResult(project=project.path, state=status.state.value, note=_note(status))


#: The head of a refusal of *finish initial curation*.
_NOT_FINISHED = "the initial curation cannot be finished"


def _note(status: CorrectionStatus) -> str:
    """Return the note of the transition that made ``status``, or ``""``."""
    if status.last is None:  # pragma: no cover - a sent event always leaves a row
        return ""
    return str(status.last.detail.get("note", ""))


def _person(by: str | None) -> Actor:
    """Return the person ``by``; raise ``RequestRefused`` for a name that is not one."""
    from tether.project import correction_states as cs  # noqa: PLC0415

    try:
        return cs.Actor.person(by)
    except ValueError as exc:
        raise RequestRefused(f"the event needs the person who sends it: {exc}") from exc


def _run_locked(
    path: str,
    refusal: Callable[[Path], str | None],
    what: str,
    send: Callable[[Project], Any],
) -> Any:
    """Open ``path``, refuse before the lock, then run ``send(project)`` under the lock."""
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    try:
        project = Project.open(path)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {path}: {exc}") from exc
    reason = refusal(project.path)
    if reason is not None:
        raise RequestRefused(f"{what}: {reason}")
    try:
        project.acquire_lock()
    except LockError as exc:
        raise CommandFailed(f"cannot take the lock of {path}: {exc}") from exc
    try:
        return send(project)
    finally:
        project.release_lock()


def run_finish_initial_curation(
    request: FinishInitialCurationRequest,
) -> FinishInitialCurationResult:
    """Send *finish initial curation*; refuse before any write when it is not allowed."""
    _person(request.by)

    def refusal(path: Path) -> str | None:
        reason = finish_initial_curation_refusal(path)
        if reason is None and not request.allow_undecided:
            reason = _undecided_refusal(path)
        return reason

    return _run_locked(
        request.project,
        refusal,
        _NOT_FINISHED,
        lambda project: finish_initial_curation(
            project, allow_undecided=request.allow_undecided, by=request.by
        ),
    )


def run_calibration_changed(request: CalibrationChangedRequest) -> CalibrationChangedResult:
    """Send *calibration evidence changes*; refuse before any write when it is not allowed."""
    _person(request.by)
    return _run_locked(
        request.project,
        calibration_changed_refusal,
        "calibration evidence changes cannot be sent",
        lambda project: send_calibration_changed(project, by=request.by),
    )


def run_calculate_again(request: CalculateAgainRequest) -> CalculateAgainResult:
    """Send *calculate again*; refuse before any write when it is not allowed."""
    _person(request.by)
    return _run_locked(
        request.project,
        calculate_again_refusal,
        "the factors cannot be calculated again",
        lambda project: recalculate(project, by=request.by),
    )
