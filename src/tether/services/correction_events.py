# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The way back from a stale correction version: two person events of G03 (#1840).

A re-extraction made while the project is in CALIBRATION_APPROVED marks the approved
``factor_version`` stale and leaves the state where it is, because G03's only edge out of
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
these are routes to two of its edges, not new ones. The application calls the two commands
with the [`Project`][tether.project.core.Project] it holds the lock through, and neither
takes nor releases that lock. The commands import the core only when they run (ADR-0100).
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
    "CalculateAgainRequest",
    "CalculateAgainResult",
    "CalibrationChangedRequest",
    "CalibrationChangedResult",
    "calculate_again_refusal",
    "calibration_changed_refusal",
    "recalculate",
    "review_stale_dependency",
    "run_calculate_again",
    "run_calibration_changed",
    "send_calibration_changed",
]

#: The command that sends *calibration evidence changes*.
CALIBRATION_CHANGED = "calibration-changed"
#: The command that sends *calculate again*.
CALCULATE_AGAIN = "calculate-again"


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
