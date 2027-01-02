# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Set and confirm the bleedthrough factor of a condition, with its source (#926).

[`set_bleedthrough_factor`][] is the Qt-free command that sets the bleedthrough (leakage)
factor α of one condition with its source and a reference text, and confirms it. It opens the
project, takes its single-writer lock, writes the record with
[`set_leakage_factor`][tether.project.leakage_factors.set_leakage_factor], and releases the
lock. The record, its versions, the confirm rule and how the correction state (G03, #925)
follows are those of [`tether.project.leakage_factors`][].

[`set_bleedthrough_factor_held`][] does the same on a [`Project`][tether.project.core.Project]
handle that already holds the lock, as [`idealize.run_held`][tether.services.idealize.run_held]
does (#1770): it neither takes nor releases the lock, so the caller keeps it. The application
holds the lock of the open project for the whole session, so its bleedthrough page (#930) is to
call this one; nothing calls it yet. [`set_bleedthrough_factor`][] refuses a project whose lock
this process already holds, since taking and releasing that lock again would end the holder's
lock under it; the refusal is the lock module's own strict claim, so no concurrent claim slips
past it.

A confirmation records a person's approval of the step ``alpha.confirm`` with its evidence, as
``tether approve`` does (ADR-0102), so it needs the report: a JSON file and its PNG images
beside it ([`report_files`][tether.project.approvals.report_files]).

Like [`tether.services.corrections`][], this is not a registered service command itself:
``tether correct bleedthrough`` (#656) calls [`set_bleedthrough_factor`][] through
[`tether.services.correction_commands`][], and the bleedthrough page of the application
(#930) calls the held form. It imports the core only when it runs (ADR-0100).
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import TYPE_CHECKING

from tether.services.base import CommandFailed, RequestRefused

if TYPE_CHECKING:
    from os import PathLike

    from tether.project.core import Project
    from tether.project.leakage_factors import LeakageFactor

__all__ = ["BleedthroughFactorResult", "set_bleedthrough_factor", "set_bleedthrough_factor_held"]


@dataclasses.dataclass(frozen=True)
class BleedthroughFactorResult:
    """The outcome of one [`set_bleedthrough_factor`][].

    ``factor`` is the latest version of the condition's factor after the call, ``state``
    the name of the correction state (G03) after it, and ``missing`` the conditions whose
    factor is still missing, in ``/molecules`` order
    ([`missing_leakage_factors`][tether.project.leakage_factors.missing_leakage_factors]).
    """

    project: Path
    factor: LeakageFactor
    state: str
    missing: tuple[str, ...]


def set_bleedthrough_factor(
    project: str | PathLike[str],
    condition_id: str,
    *,
    alpha: float,
    source: str,
    reference: str,
    report: str | PathLike[str] | None = None,
    confirm: bool = True,
    by: str | None = None,
) -> BleedthroughFactorResult:
    """Set the bleedthrough factor of ``condition_id`` with its source, and confirm it.

    ``source`` is one of [`SOURCES`][tether.project.leakage_factors.SOURCES] and
    ``reference`` the reference text of that source. With ``confirm`` (the default) the
    factor is confirmed in the same write, which needs a factor that the confirm rule admits
    ([`confirm_problem`][tether.project.leakage_factors.confirm_problem]) and the evidence
    ``report``. With ``confirm=False`` the call adds no confirmation: a value, source and
    reference that differ from the latest version are stored as a new version that is not
    confirmed, and the same three store no version and return the latest version as it is,
    confirmed or not. ``by`` is the name of the person; ``None`` reads it as the ``labeler`` of a
    curation label is ([`default_labeler`][tether.project.labels.default_labeler]).

    It takes the project's single-writer lock and releases it. A caller that holds the lock
    calls [`set_bleedthrough_factor_held`][] with its handle instead.

    Raises [`RequestRefused`][tether.services.base.RequestRefused], and writes nothing,
    when the value, the source, the reference, the report or the name is not valid, or the
    project cannot be opened. Raises [`CommandFailed`][tether.services.base.CommandFailed]
    when the project cannot be locked, its lock carries this process's identity (another
    handle holds it, or one left it behind), or the store refuses the write: no molecule has
    the condition, a text cannot be stored, or the correction state does not take the change.
    """
    from tether.project import lock  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415

    value, name = _checked(alpha, source, reference, report=report, confirm=confirm, by=by)
    me = lock.local_identity()
    try:
        opened = Project.open(project)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {project}: {exc}") from exc
    try:
        # Strict: a lock that is already there is refused, this process's own included.
        # Taking that one again would write a new nonce over its holder's, and releasing
        # it would remove it, so the holder's next write would fail (#1770).
        held = lock.acquire(opened.path, identity=me, allow_existing_owner=False)
    except lock.LockedError as exc:
        if exc.owner is not None and exc.owner.identity == me:
            raise CommandFailed(
                f"the lock of {project} carries this process's identity, so another handle "
                "holds it or one left it behind; set the factor on the handle that holds it "
                "(set_bleedthrough_factor_held), or release a lock left behind first"
            ) from exc
        raise CommandFailed(f"cannot take the lock of {project}: {exc}") from exc
    except (lock.LockError, OSError) as exc:
        # OSError: the lock's lifecycle guard gives up with TimeoutError (#1787).
        raise CommandFailed(f"cannot take the lock of {project}: {exc}") from exc
    opened._held_lock = held  # the handle releases it, nonce-checked, below
    try:
        return _write(
            opened,
            condition_id,
            alpha=value,
            source=source,
            reference=reference,
            report=report,
            confirm=confirm,
            name=name,
        )
    finally:
        opened.release_lock()


def set_bleedthrough_factor_held(
    project: Project,
    condition_id: str,
    *,
    alpha: float,
    source: str,
    reference: str,
    report: str | PathLike[str] | None = None,
    confirm: bool = True,
    by: str | None = None,
) -> BleedthroughFactorResult:
    """Set the bleedthrough factor on a ``project`` handle that already holds the lock.

    The same command as [`set_bleedthrough_factor`][], with the same arguments, checks and
    errors, on the caller's open [`Project`][tether.project.core.Project] instead of a path.
    It neither takes nor releases the project's single-writer lock: the write checks the
    exact lock that the handle holds, and the caller keeps it after the call, whatever the
    outcome. The application's bleedthrough page (#930) is to call it with the handle of the
    open project, as "Idealize project…" calls
    [`idealize.run_held`][tether.services.idealize.run_held]; nothing calls it yet.

    Raises [`RequestRefused`][tether.services.base.RequestRefused], and writes nothing,
    when the value, the source, the reference, the report or the name is not valid. Raises
    [`CommandFailed`][tether.services.base.CommandFailed] when the handle does not hold the
    project's lock, or the store refuses the write, as [`set_bleedthrough_factor`][] says.
    """
    value, name = _checked(alpha, source, reference, report=report, confirm=confirm, by=by)
    return _write(
        project,
        condition_id,
        alpha=value,
        source=source,
        reference=reference,
        report=report,
        confirm=confirm,
        name=name,
    )


def _checked(
    alpha: float,
    source: str,
    reference: str,
    *,
    report: str | PathLike[str] | None,
    confirm: bool,
    by: str | None,
) -> tuple[float, str]:
    """Return the factor and the person's name, or refuse the request before any write."""
    from tether.project.approvals import report_files  # noqa: PLC0415
    from tether.project.labels import default_labeler  # noqa: PLC0415
    from tether.project.leakage_factors import SOURCES, confirm_problem  # noqa: PLC0415

    try:
        value = float(alpha)
    except (TypeError, ValueError) as exc:
        raise RequestRefused(f"a bleedthrough factor is a number, not {alpha!r}") from exc
    if not math.isfinite(value):
        raise RequestRefused(f"a bleedthrough factor must be a finite number, not {value!r}")
    if source not in ("", *SOURCES):
        raise RequestRefused(
            f"unknown source {source!r} of a bleedthrough factor (known: {', '.join(SOURCES)})"
        )
    if confirm:
        problem = confirm_problem(value, source, reference)
        if problem is not None:
            raise RequestRefused(f"the bleedthrough factor cannot be confirmed: {problem}")
        if report is None:
            raise RequestRefused("a confirmation of a bleedthrough factor needs its report")
        try:
            report_files(report)
        except ValueError as exc:
            raise RequestRefused(f"a confirmation needs its report: {exc}") from exc
    name = by if by is not None else default_labeler()
    if not name.strip():
        raise RequestRefused("a bleedthrough factor needs the name of the person")
    return value, name


def _write(
    project: Project,
    condition_id: str,
    *,
    alpha: float,
    source: str,
    reference: str,
    report: str | PathLike[str] | None,
    confirm: bool,
    name: str,
) -> BleedthroughFactorResult:
    """Write the factor on ``project``, whose handle holds the lock, and read the outcome.

    The write and both reads run under one hold of the project's transition lock, which is
    reentrant, so two threads that share one held handle each get a state and a list of
    missing factors that the project held together, right after their own write (#1787).
    """
    from tether.project import correction_states  # noqa: PLC0415
    from tether.project.correction_states import Actor, read_correction_state  # noqa: PLC0415
    from tether.project.leakage_factors import (  # noqa: PLC0415
        missing_leakage_factors,
        set_leakage_factor,
    )
    from tether.project.lock import LockError  # noqa: PLC0415

    try:
        with correction_states._transition_lock(project.path):
            factor = set_leakage_factor(
                project,
                condition_id,
                alpha=alpha,
                source=source,
                reference=reference,
                actor=Actor.person(name),
                confirm=confirm,
                report=report,
            )
            state = read_correction_state(project.path).state.value
            missing = tuple(missing_leakage_factors(project.path))
    except KeyError as exc:
        raise CommandFailed(str(exc.args[0]) if exc.args else str(exc)) from exc
    except (LockError, OSError, ValueError) as exc:
        raise CommandFailed(str(exc)) from exc
    return BleedthroughFactorResult(
        project=project.path, factor=factor, state=state, missing=missing
    )
