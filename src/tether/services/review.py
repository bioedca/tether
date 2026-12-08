# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``finish-review`` service command: finish the corrected review of a project (#931).

``tether finish-review PROJECT`` stores a review snapshot and takes the project from
CORRECTED_REVIEW to ANALYSIS_READY (G03 *finish review*), as **Finish review** does in the
application. The snapshot is the one of [`tether.project.review_snapshots`][]: the applied
correction version, the version of the label set, of the analysis windows and of the bleach
boundaries, and who finished and when.

Who finished is a person or a recipe (ADR-0102 §4): ``by`` names the person (``None`` reads it
as the ``labeler`` of a curation label is), and ``policy`` is the text of the rule a recipe
step names instead, which the snapshot and the transition record as a ``policy`` actor. A
request gives one of the two, never both.

[`finish_review_refusal`][] says, with no lock, why the review cannot be finished now (#898),
and [`review_status`][] is what the review page of the application shows;
[`finish_corrected_review`][] is the call the application makes with the
[`Project`][tether.project.core.Project] it holds the lock through. The command imports the
core only when it runs (ADR-0100).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable
    from os import PathLike

    from tether.project.core import Project
    from tether.project.correction_states import Actor
    from tether.project.review_snapshots import ReviewSnapshot

__all__ = [
    "FinishReviewRequest",
    "FinishReviewResult",
    "ReviewStatus",
    "finish_corrected_review",
    "finish_review_refusal",
    "review_status",
    "run",
]


@dataclasses.dataclass(frozen=True, kw_only=True)
class FinishReviewRequest(Request):
    """Finish the corrected review of ``project``, by a person or by a recipe policy.

    ``by`` is the person's name (``None``: the
    [`default_labeler`][tether.project.labels.default_labeler]); ``policy`` is the rule a
    recipe step names, recorded as the actor in place of a person.
    """

    COMMAND: ClassVar[str] = "finish-review"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("project",)
    PROJECT_FIELD: ClassVar[str | None] = "project"

    project: str
    by: str | None = None
    policy: str | None = None


@dataclasses.dataclass(frozen=True)
class FinishReviewResult:
    """The outcome of a ``finish-review`` command: the project and its stored snapshot."""

    project: Path
    snapshot: ReviewSnapshot


@dataclasses.dataclass(frozen=True)
class ReviewStatus:
    """What the review page shows for one project (a read, no lock).

    ``state`` is the correction state by name; ``refusal`` why the review cannot be finished
    now, or ``None``; ``in_force`` the snapshot of the present ANALYSIS_READY, or ``None``;
    ``latest`` the last stored snapshot, in force or not.
    """

    state: str
    refusal: str | None
    in_force: ReviewSnapshot | None
    latest: ReviewSnapshot | None


def review_status(path: str | PathLike[str]) -> ReviewStatus:
    """Return the [`ReviewStatus`][] of the project at ``path`` (a read, no lock)."""
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415
    from tether.project.review_snapshots import (  # noqa: PLC0415
        read_review_snapshots,
        review_snapshot_in_force,
    )

    snapshots = read_review_snapshots(path)
    return ReviewStatus(
        state=read_correction_state(path).state.value,
        refusal=finish_review_refusal(path),
        in_force=review_snapshot_in_force(path),
        latest=snapshots[-1] if snapshots else None,
    )


def finish_review_refusal(path: str | PathLike[str]) -> str | None:
    """Return why the review of the project at ``path`` cannot be finished now, else ``None``.

    A read with no lock ([`finish_review_refusal`][
    tether.project.review_snapshots.finish_review_refusal]); the text completes "… because …".
    """
    from tether.project.review_snapshots import (  # noqa: PLC0415
        finish_review_refusal as refusal,
    )

    return refusal(path)


def _actor(by: str | None, policy: str | None) -> Actor:
    """Return the person ``by`` or the recipe ``policy``; raise ``RequestRefused`` otherwise."""
    from tether.project.correction_states import Actor  # noqa: PLC0415

    if by is not None and policy is not None:
        raise RequestRefused("a review is finished by a person (--by) or a policy, not both")
    try:
        return Actor.policy(policy) if policy is not None else Actor.person(by)
    except ValueError as exc:
        raise RequestRefused(f"a finished review needs who finished it: {exc}") from exc


def finish_corrected_review(
    project: Project,
    *,
    by: str | None = None,
    policy: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> ReviewSnapshot:
    """Finish the review of ``project``, whose lock the caller holds, and return the snapshot.

    [`finish_review_refusal`][], read now, must pass, or this raises
    [`RequestRefused`][tether.services.base.RequestRefused] and writes nothing. Then it is
    [`finish_review`][tether.project.review_snapshots.finish_review]. The caller's lock is
    neither taken nor released here. Raises [`CommandFailed`][tether.services.base.CommandFailed]
    when the store refuses the write or the lock is not this writer's.
    """
    from tether.project.lock import LockError  # noqa: PLC0415
    from tether.project.review_snapshots import finish_review  # noqa: PLC0415

    actor = _actor(by, policy)
    refusal = finish_review_refusal(project.path)
    if refusal is not None:
        raise RequestRefused(f"the review cannot be finished: {refusal}")
    try:
        return finish_review(project, actor, write_guard=write_guard)
    except (LockError, OSError, ValueError) as exc:
        raise CommandFailed(str(exc)) from exc


def run(request: FinishReviewRequest) -> FinishReviewResult:
    """Finish the review; refuse before any write when it cannot be finished now."""
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    _actor(request.by, request.policy)
    try:
        project = Project.open(request.project)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {request.project}: {exc}") from exc
    try:
        refusal = finish_review_refusal(project.path)
    except (OSError, ValueError, KeyError) as exc:
        raise RequestRefused(f"cannot read {request.project}: {exc}") from exc
    if refusal is not None:
        raise RequestRefused(f"the review cannot be finished: {refusal}")
    try:
        project.acquire_lock()
    except LockError as exc:
        raise CommandFailed(f"cannot take the lock of {request.project}: {exc}") from exc
    try:
        snapshot = finish_corrected_review(project, by=request.by, policy=request.policy)
    finally:
        project.release_lock()
    return FinishReviewResult(project=project.path, snapshot=snapshot)
