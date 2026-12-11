# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Approve the correction factors as a frozen version, and apply it (#929).

[`approve_corrections`][] and [`apply_correction`][] are the Qt-free commands behind the two
person events of G03 that freeze and apply the factors: *approve* (GAMMA_REVIEW to
CALIBRATION_APPROVED) and *apply correction version* (to CORRECTED_REVIEW). The versions, what
they freeze and what applying one writes are those of [`tether.project.correction_versions`][].
[`approval_refusal`][] and [`apply_refusal`][] say, with no lock, why a control is disabled
(#898), and [`approved_version_stale_marks`][] why an apply that is allowed is wasted (#1796).

Each command takes the caller's [`Project`][tether.project.core.Project], which holds the
single-writer lock, and neither takes nor releases it, so a caller that keeps its lock (the
application) keeps it. ``write_guard`` is the caller's check of that lock, as for
[`apply_override`][tether.services.corrections.apply_override].

Like [`tether.services.corrections`][], this is not a registered service command itself:
``tether correct approve`` and ``tether correct apply`` (#656) call it through
[`tether.services.correction_commands`][], and the review pages of the application (#930)
call it too. It imports the core only when it runs (ADR-0100).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tether.services.base import CommandFailed, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable
    from os import PathLike
    from pathlib import Path

    from tether.project.core import Project
    from tether.project.correction_versions import AppliedVersion, CorrectionVersion
    from tether.project.jobs import StaleMark

__all__ = [
    "apply_correction",
    "apply_refusal",
    "approval_refusal",
    "approve_corrections",
    "approved_version_stale_marks",
]


def approval_refusal(path: str | PathLike[str]) -> str | None:
    """Return why the factors may not be approved now, else ``None`` (a read, no lock).

    An approval needs the correction state GAMMA_REVIEW, a confirmed bleedthrough factor
    for each condition of the molecules (#1761) whose α each of its molecules with frames
    carries exactly (#1795), and a finite γ above 0 for each condition of the molecules with
    frames, carried by each of its molecules with frames. The text
    completes "… because …". It reads the γ as the approval reads it, and builds no frozen
    version (#1791).
    """
    import h5py  # noqa: PLC0415

    from tether.project import correction_versions as cv  # noqa: PLC0415
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415

    state = read_correction_state(path).state.value
    if state != "GAMMA_REVIEW":
        return f"the correction state is {state}, and the factors are approved in GAMMA_REVIEW"
    with h5py.File(path, "r") as f:
        missing = cv._guard_alpha(f)
        if missing is not None:
            return missing
        applied = cv._applied(f)
        off = cv._guard_record_alpha(f, applied)
    gamma, named = cv._guard_gamma(*cv._gamma_inputs(applied))
    if gamma is None:
        return f"each condition needs a finite γ above 0 ({named})"
    return off


def apply_refusal(path: str | PathLike[str]) -> str | None:
    """Return why the approved version may not be applied now, else ``None`` (a read, no lock).

    Applying needs the correction state CALIBRATION_APPROVED, entered by an approval that
    froze a version stored in the project and unchanged since (its SHA-256 values hold).
    The text completes "… because …". The version is read once, so a project replaced
    meanwhile is refused rather than raising (#1791).
    """
    from tether.project import correction_versions as cv  # noqa: PLC0415
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415

    state = read_correction_state(path).state.value
    if state != "CALIBRATION_APPROVED":
        return f"the correction state is {state}, and a version is applied in CALIBRATION_APPROVED"
    held = "the approval froze no correction version that the project holds"
    approved = cv.approved_correction_version(path)
    if approved is None:
        return held
    try:
        cv.read_correction_version(path, approved)
    except KeyError:
        return held
    except ValueError as exc:
        return str(exc)
    return None


def approved_version_stale_marks(path: str | PathLike[str]) -> tuple[StaleMark, ...]:
    """Return the stale marks of the approved correction version, else ``()`` (a read, no lock).

    The approved version is the ``factor_version`` of the last *approve*. A re-extraction
    while that approval is in force marks it stale (ADR-0103 edges 7 and 8) and leaves the
    state where it is. In CALIBRATION_APPROVED [`apply_refusal`][] still allows the apply,
    and *finish review* then refuses the version for these same marks (#1796). Each mark
    says why: its ``event``, and the record it came from. The transitions and the marks are
    read in one open of the file.
    """
    import dataclasses  # noqa: PLC0415

    import h5py  # noqa: PLC0415

    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project.jobs import StaleMark  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        rows = [r for r in cs._rows(f) if r["scope"] == cs.PROJECT_SCOPE]
        marks = cs._stale_mark_rows(f)
    approved = cs._approved_versions(rows).get("factor_version", "")
    if not approved:
        return ()
    names = [field.name for field in dataclasses.fields(StaleMark)]
    return tuple(
        StaleMark(**{**{n: m[n] for n in names}, "edge": int(m["edge"])})
        for m in marks
        if m["node"] == "factor_version" and m["instance"] == approved
    )


def approve_corrections(
    project: Project,
    *,
    report: str | Path | None = None,
    by: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> CorrectionVersion:
    """Approve the factors of ``project`` as a new frozen version, and return it.

    [`approval_refusal`][], read now, must pass, or this raises
    [`RequestRefused`][tether.services.base.RequestRefused] and writes nothing. Then it is
    [`approve_correction_version`][tether.project.correction_versions.approve_correction_version]
    by the person ``by`` (``None`` reads it as the ``labeler`` of a curation label is). With
    ``report``, a ``gamma.approve`` approval of each condition records it as the evidence.
    Raises [`CommandFailed`][tether.services.base.CommandFailed] when the store refuses the
    write or the lock is not this writer's.
    """
    from tether.project import correction_versions as cv  # noqa: PLC0415
    from tether.project.correction_states import Actor  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    refusal = approval_refusal(project.path)
    if refusal is not None:
        raise RequestRefused(f"the factors cannot be approved: {refusal}")
    try:
        actor = Actor.person(by)
        return cv.approve_correction_version(project, actor, report=report, write_guard=write_guard)
    except (LockError, OSError, ValueError) as exc:
        raise CommandFailed(str(exc)) from exc


def apply_correction(
    project: Project,
    *,
    version: int | None = None,
    by: str | None = None,
    write_guard: Callable[[], None] | None = None,
) -> AppliedVersion:
    """Apply the approved correction version to ``project``, and return the counts.

    [`apply_refusal`][], read now, must pass, or this raises
    [`RequestRefused`][tether.services.base.RequestRefused] and writes nothing. Then it is
    [`apply_correction_version`][tether.project.correction_versions.apply_correction_version]
    by the person ``by``; ``version``, when given, must be the approved one, or this
    raises [`RequestRefused`][tether.services.base.RequestRefused] too. Raises
    [`CommandFailed`][tether.services.base.CommandFailed] when the store refuses the write
    or the lock is not this writer's.
    """
    from tether.project import correction_versions as cv  # noqa: PLC0415
    from tether.project.correction_states import Actor  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    refusal = apply_refusal(project.path)
    approved = cv.approved_correction_version(project.path)
    if refusal is None and version is not None and int(version) != approved:
        refusal = f"version {version} is not the approved one, {approved}"
    if refusal is not None:
        raise RequestRefused(f"the correction version cannot be applied: {refusal}")
    try:
        actor = Actor.person(by)
        return cv.apply_correction_version(project, actor, version=version, write_guard=write_guard)
    except (LockError, OSError, ValueError) as exc:
        raise CommandFailed(str(exc)) from exc
