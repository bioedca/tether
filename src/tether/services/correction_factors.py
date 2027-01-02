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
``tether approve`` does (ADR-0102), so it needs the report: a JSON file and the PNG images
beside it whose names start with its stem. When a recipe run stopped there for the condition,
the approval records the identity of that recipe too.

[`confirm_by_policy`][] is ``correct bleedthrough`` as a step of a recipe (#2658): the
``alpha.confirm`` policy of the step gives the factor of each condition, or the run stops for a
person. Its approvals name the policy and the recipe, never a person.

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
    from collections.abc import Callable
    from os import PathLike

    from tether.project.core import Project
    from tether.project.correction_states import Actor
    from tether.project.leakage_factors import LeakageFactor
    from tether.services.correction_commands import (
        CorrectBleedthroughRequest,
        CorrectBleedthroughResult,
    )
    from tether.services.correction_evidence import ConditionFactor, DecidedFactor
    from tether.services.recipe import ApprovalGate, Policy

__all__ = [
    "BleedthroughFactorResult",
    "confirm_by_policy",
    "set_bleedthrough_factor",
    "set_bleedthrough_factor_held",
]

_STEP = "alpha.confirm"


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
            actor=_person(name),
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
        actor=_person(name),
    )


def _person(name: str) -> Actor:
    from tether.project.correction_states import Actor  # noqa: PLC0415

    return Actor.person(name)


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
    actor: Actor,
    recipe: tuple[str, int] | None = None,
) -> BleedthroughFactorResult:
    """Write the factor on ``project``, whose handle holds the lock, and read the outcome.

    The write and both reads run under one hold of the project's transition lock, which is
    reentrant, so two threads that share one held handle each get a state and a list of
    missing factors that the project held together, right after their own write (#1787).
    ``recipe`` is the recipe of a policy; with none, the recipe whose run stopped for this
    condition is read, so that the approval names it.
    """
    from tether.project import correction_states  # noqa: PLC0415
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415
    from tether.project.leakage_factors import (  # noqa: PLC0415
        approval_subject,
        missing_leakage_factors,
        set_leakage_factor,
    )
    from tether.project.lock import LockError  # noqa: PLC0415
    from tether.services.recipe import stopped_recipe  # noqa: PLC0415

    try:
        with correction_states._transition_lock(project.path):
            if confirm and recipe is None:
                subject = approval_subject(condition_id)
                recipe = stopped_recipe(project.path, step=_STEP, subject=subject)
            factor = set_leakage_factor(
                project,
                condition_id,
                alpha=alpha,
                source=source,
                reference=reference,
                actor=actor,
                confirm=confirm,
                report=report,
                recipe=recipe,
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


# --- a recipe step ------------------------------------------------------------------------------


def _by_rule(path: Path, policy: Policy, condition: ConditionFactor) -> DecidedFactor | str:
    """Return the factor that ``policy`` approves for ``condition``, or why it approves none."""
    from tether.project.leakage_factors import (  # noqa: PLC0415
        SOURCE_ESTIMATED,
        SOURCE_MANUAL,
        confirm_problem,
        estimate_is_outdated,
    )
    from tether.services.correction_evidence import DecidedFactor  # noqa: PLC0415

    if policy.rule == "value":
        alpha, source = float(policy.values["alpha"]), SOURCE_MANUAL
        reference = policy.values["source"]
    else:
        needed, found = policy.values["min_qualifying_traces"], condition.n_qualifying or 0
        if condition.estimate is None:
            return "the project holds no estimate of α for it"
        if estimate_is_outdated(path, condition.condition_id):
            return "its molecules changed after the leakage pass, so run that pass again"
        if found < needed:
            return f"its α was estimated from {found} molecule(s), and the rule needs {needed}"
        alpha, source = condition.estimate, SOURCE_ESTIMATED
        reference = estimate_reference(found)
    problem = confirm_problem(alpha, source, reference)
    return problem or DecidedFactor(condition.condition_id, alpha, source, reference)


def estimate_reference(n_qualifying: int) -> str:
    """Return the reference text of an estimate that is confirmed as the leakage pass gave it."""
    return f"the leakage pass of this project, {n_qualifying} qualifying molecule(s)"


def confirm_by_policy(
    request: CorrectBleedthroughRequest, approvals: ApprovalGate
) -> CorrectBleedthroughResult:
    """Confirm the bleedthrough factor of each condition by the policy of a recipe step (#2658).

    ``request.condition`` names the one condition to ask for; ``None`` asks for each condition of
    the molecules, in their order. A condition whose factor is confirmed already is kept, and a
    *confirm bleedthrough factor* event that an earlier attempt failed to send is sent. For each
    other one the ``alpha.confirm`` policy decides (ADR-0102 §3): ``estimate`` confirms the
    stored estimate of the leakage pass, unless the molecules of the condition changed after the
    pass, and ``value`` the α that the policy gives. No estimator runs. The approval names the
    policy text, the recipe and a new bleedthrough report.

    When the rule does not approve, ``stop`` stops the run, ``fail`` goes on with the other
    conditions and then fails the step, and ``apparent`` keeps the condition in apparent E
    ([`keep_condition_apparent`][tether.project.correction_versions.keep_condition_apparent]).
    None of them records an approval. With no policy the run stops before the first condition
    that is not confirmed.

    Raises [`ApprovalStop`][tether.services.recipe.ApprovalStop] when a person must act, with a
    new report; [`RequestRefused`][tether.services.base.RequestRefused], with nothing written,
    when the condition is not in the project, or a ``value`` policy meets several conditions;
    and [`CommandFailed`][tether.services.base.CommandFailed] for ``fail``, the lock or a write.
    """
    from tether.services import correction_commands as commands  # noqa: PLC0415

    if request.alpha is not None or request.by is not None or not request.confirm:
        raise RequestRefused(f"a recipe confirms a factor only with an {_STEP} policy")
    written: list[Path] = []

    def work(held: Project, guard: Callable[[], None]) -> CorrectBleedthroughResult:
        return _confirm_each(request, approvals, held, guard, written)

    project = commands._open(request.project)
    try:
        return commands._locked(project, work, records_evidence=True)
    except BaseException:
        commands._remove_unrecorded(project.path, written)
        raise


def _confirm_each(
    request: CorrectBleedthroughRequest,
    approvals: ApprovalGate,
    held: Project,
    guard: Callable[[], None],
    written: list[Path],
) -> CorrectBleedthroughResult:
    """Ask the policy for each condition, on a ``held`` handle that has the writer lock."""
    from tether.project.correction_states import Actor  # noqa: PLC0415
    from tether.project.correction_versions import keep_condition_apparent  # noqa: PLC0415
    from tether.project.leakage_factors import (  # noqa: PLC0415
        _send_confirmation,
        approval_subject,
        missing_leakage_factors,
    )
    from tether.services.correction_commands import (  # noqa: PLC0415
        CorrectBleedthroughResult,
        _new_report,
    )
    from tether.services.correction_evidence import (  # noqa: PLC0415
        BLEEDTHROUGH,
        bleedthrough_evidence,
    )
    from tether.services.corrections import correction_state_name  # noqa: PLC0415
    from tether.services.recipe import ApprovalStop  # noqa: PLC0415

    def stop(subject: str, **why: str) -> ApprovalStop:
        report = _new_report(held.path, BLEEDTHROUGH, None)
        return ApprovalStop(_STEP, subject, project=request.project, report=str(report), **why)

    asked = bleedthrough_evidence(held.path).conditions
    if request.condition is not None:
        asked = tuple(c for c in asked if c.condition_id == request.condition)
    if not asked:
        named = "" if request.condition is None else f" with the condition {request.condition!r}"
        raise RequestRefused(f"the project has no molecule{named}, so no factor to confirm")
    policy = approvals.step.policy
    if policy is not None and policy.rule == "value" and len(asked) > 1:
        raise RequestRefused(
            f"the {_STEP} policy gives one α, and the project has {len(asked)} conditions; name "
            "the condition of that α in the step's 'condition' field"
        )
    confirmed: list[LeakageFactor] = []
    apparent: list[tuple[str, str]] = []
    failed: list[str] = []
    for condition in asked:
        if (factor := condition.factor) is not None and factor.confirmed:
            # Kept, but an event of an earlier attempt that failed is still sent.
            _send_confirmation(held, factor.confirmed_by, factor)
            continue
        subject = approval_subject(condition.condition_id)
        if policy is None:
            raise stop(subject)
        decided = _by_rule(held.path, policy, condition)
        if not isinstance(decided, str):
            evidence = _new_report(held.path, BLEEDTHROUGH, decided)
            written.append(evidence)
            result = _write(
                held,
                condition.condition_id,
                alpha=float(decided.alpha),
                source=decided.source,
                reference=decided.reference,
                report=evidence,
                confirm=True,
                actor=Actor.policy(policy.text),
                recipe=(approvals.recipe.sha256, approvals.recipe.version),
            )
            confirmed.append(result.factor)
        elif policy.otherwise == "stop":
            raise stop(subject, reason=decided)
        elif policy.otherwise == "fail":
            failed.append(f"{subject}: {decided}")
        else:
            keep_condition_apparent(held, condition.condition_id, write_guard=guard)
            apparent.append((subject, decided))
    if failed:
        raise CommandFailed(f"α is not confirmed ({_STEP} otherwise: fail): {'; '.join(failed)}")
    return CorrectBleedthroughResult(
        project=held.path,
        factor=None,
        state=correction_state_name(held.path),
        missing=tuple(missing_leakage_factors(held.path)),
        report=None,
        changed=bool(confirmed),
        confirmed=tuple(confirmed),
        apparent=tuple(apparent),
    )
