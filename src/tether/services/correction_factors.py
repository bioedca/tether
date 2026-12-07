# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Set and confirm the bleedthrough factor of a condition, with its source (#926).

[`set_bleedthrough_factor`][] is the Qt-free command that sets the bleedthrough (leakage)
factor α of one condition with its source and a reference text, and confirms it. It opens the
project, takes its single-writer lock, writes the record with
[`set_leakage_factor`][tether.project.leakage_factors.set_leakage_factor], and releases the
lock. The record, its versions, the confirm rule and how the correction state (G03, #925)
follows are those of [`tether.project.leakage_factors`][].

A confirmation records a person's approval of the step ``alpha.confirm`` with its evidence, as
``tether approve`` does (ADR-0102), so it needs the report: a JSON file and the PNG images
beside it whose names start with its stem.

Like [`tether.services.corrections`][], this is not a registered service command: it has no
command-line subcommand of its own. ``tether correct`` (#656) adds the option that calls it,
and the bleedthrough page of the application (#930) calls it too. It imports the core only
when it runs (ADR-0100).
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import TYPE_CHECKING

from tether.services.base import CommandFailed, RequestRefused

if TYPE_CHECKING:
    from os import PathLike

    from tether.project.leakage_factors import LeakageFactor

__all__ = ["BleedthroughFactorResult", "set_bleedthrough_factor"]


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

    Raises [`RequestRefused`][tether.services.base.RequestRefused], and writes nothing,
    when the value, the source, the reference, the report or the name is not valid, or the
    project cannot be opened. Raises [`CommandFailed`][tether.services.base.CommandFailed]
    when the project cannot be locked or the store refuses the write: no molecule has the
    condition, or the correction state does not take the change.
    """
    from tether.project.approvals import report_files  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.correction_states import Actor, read_correction_state  # noqa: PLC0415
    from tether.project.labels import default_labeler  # noqa: PLC0415
    from tether.project.leakage_factors import (  # noqa: PLC0415
        SOURCES,
        confirm_problem,
        missing_leakage_factors,
        set_leakage_factor,
    )
    from tether.project.lock import LockError  # noqa: PLC0415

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
    try:
        opened = Project.open(project)
    except (OSError, ValueError) as exc:
        raise RequestRefused(f"cannot open {project}: {exc}") from exc
    try:
        opened.acquire_lock()
    except LockError as exc:
        raise CommandFailed(f"cannot take the lock of {project}: {exc}") from exc
    try:
        factor = set_leakage_factor(
            opened,
            condition_id,
            alpha=value,
            source=source,
            reference=reference,
            actor=Actor.person(name),
            confirm=confirm,
            report=report,
        )
        state = read_correction_state(opened.path).state.value
        missing = tuple(missing_leakage_factors(opened.path))
    except KeyError as exc:
        raise CommandFailed(str(exc.args[0]) if exc.args else str(exc)) from exc
    except (LockError, OSError, ValueError) as exc:
        raise CommandFailed(str(exc)) from exc
    finally:
        opened.release_lock()
    return BleedthroughFactorResult(
        project=opened.path, factor=factor, state=state, missing=missing
    )
