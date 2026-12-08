# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve + stamp each molecule's correction method, with the apparent-E fallback (M3, FR-CORRECT).

The last step of the M3 correction chain (``photobleach → leakage α → γ →
corrected FRET``; PRD §7.2, Appendix B.2). Given the per-molecule factors written by
the earlier passes — the global leakage ``/molecules.alpha`` (PR #75) and the
per-molecule ``/molecules.gamma`` (PR #76) — this writer decides, **per molecule**,
whether an absolute γ-corrected efficiency can be formed and records *how* E is to be
computed downstream:

* ``/molecules.correction_method`` — one of
  [`METHOD_CORRECTED`][], [`METHOD_MANUAL`][], [`METHOD_APPARENT_UNAVAILABLE`][]
  (total correction failure), or [`METHOD_APPARENT_TOGGLE`][] (user asked to view
  apparent E despite valid factors). The GUI/analysis derive the per-frame E from this
  tag: an ``apparent-E`` method uses [`tether.fret.apparent_fret`][] (``α=0, γ=1``);
  otherwise [`tether.fret.corrected_fret`][] with the molecule's applied
  ``/molecules.alpha`` and ``/molecules.gamma``.
* ``/molecules.correction_confidence`` — ``1.0`` when a real photophysical correction
  (finite α and γ > 0, estimated or manually entered) was applied, ``0.0`` when the
  molecule fell back to apparent E. (A finer confidence distinguishing a molecule's
  *own* γ from the population-median fallback is deferred to the staleness-flagging
  PR, which persists that per-molecule distinction; ``correction_confidence`` here is a
  provenance flag, not a statistical interval.)
* ``/settings/correction`` — an additive provenance group (like ``/settings/gamma``):
  the effective toggle/overrides, the per-method counts, the ``total_failure`` flag,
  and the app version (NFR-REPRO), with the factors, the molecule count and the
  ``total_failure`` flag of each condition in its ``conditions`` attribute (#624).
  Recomputable — overwritten on each pass.

**The total-correction-failure path (PRD §7.2).** The min-qualifying-traces gate is
applied *before* the population median by the earlier α/γ passes, so a withheld factor
arrives here as the ``NaN`` "no factor computed" sentinel — never a fabricated value.
This writer therefore never lets a missing factor become a NaN in E: a molecule whose
effective α or γ is missing (or γ ≤ 0) is stamped
[`METHOD_APPARENT_UNAVAILABLE`][] and rendered as apparent E (the *expected* case for
the lab's typical pure-FRET acquisitions lacking a clean acceptor-bleach step). That does
not make every frame finite: a frame whose denominator is zero gives NaN, because the ratio
is not defined there ([`tether.fret.corrected_fret`][]). For apparent E that is a frame
with zero total intensity; for corrected E it is a zero ``I_A,corr + γ·I_D,corr``, so a
frame with both channels at zero is NaN in both. This is the headless decision and
provenance that the application's correction-failure banner and its two recovery actions
read ([`tether.services.corrections`][], #361).

**Per condition (#624).** The §7.2 total-correction-failure rule is evaluated for each
condition as well as for the pass: a condition none of whose molecules carries a
correction is recorded with ``total_failure`` in ``conditions``, while ``total_failure`` of
the summary and of the group still means that no molecule of the pass carries one.

**Apparent-E toggle.** ``apparent_e_only=True`` stamps every analysable molecule
[`METHOD_APPARENT_TOGGLE`][] regardless of factor availability, so a project can be
kept on apparent E deliberately; re-running without the toggle restores the corrected
methods (the toggle round-trips through ``/settings/correction``). A pass with no override
targets every condition it examines, so that round trip holds. A pass with an override
targets the condition the override names only: a molecule of another condition stamped
[`METHOD_APPARENT_TOGGLE`][] keeps that stamp, so the recovery from a failure in one
condition never turns another condition kept in apparent E by choice into a failure or into
corrected E (#1769).

**Manual override.** ``alpha_override`` / ``gamma_override`` supply a manual
per-condition factor (a §7.2 recovery action, or an override of a successfully
estimated factor). The factors are scoped per condition (#624, ADR-0158), so an override
applies to **the condition the caller names** with ``condition_id``: it is written into
``/molecules.alpha`` / ``/molecules.gamma`` of every examined molecule of that condition
(so those fields remain the single source of the *effective applied* factor the
staleness hash keys on) and the molecule is stamped [`METHOD_MANUAL`][]; the other
conditions keep their estimated factors. Where the pass examines one condition only,
``condition_id`` may be left out and the override applies to it, as before #624; with
several conditions an override that names none is refused. A condition whose molecules
carry a manual factor from an earlier pass keeps it, stamped [`METHOD_MANUAL`][] with its
recorded factors and sources, when a later pass supplies one for another condition; a pass
with no override at all stamps them [`METHOD_CORRECTED`][] as before #624. The finer per-molecule
fallback scope of a γ override (re-stale fallback molecules only; PRD §5.1) is deferred
to the staleness-flagging PR, which persists own-vs-fallback γ. ``apparent_e_only``
takes precedence over an override (an explicit request to view apparent E wins).

Unlike the α/γ passes, this writer **does not require** the factors to be present —
graceful degradation to apparent E is the whole point (corrections are never required
to *view* traces; PRD §7.2). It only reads ``/molecules`` (no ``/traces`` needed: the
per-frame E is derived downstream). The single-writer ``.lock`` is the caller's
responsibility, mirroring [`tether.project.gamma.compute_gamma`][].
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from tether.io.schema import TABLE
from tether.project._condition_scope import (
    condition_ids,
    finite_or_none,
    group_by_condition,
    read_conditions,
    write_conditions,
)
from tether.project._guarded_publish import guarded_project_write

if TYPE_CHECKING:
    from tether.project.core import Project
    from tether.project.correction_states import Actor

__all__ = [
    "CORRECTED_METHODS",
    "METHOD_APPARENT_TOGGLE",
    "METHOD_APPARENT_UNAVAILABLE",
    "METHOD_CORRECTED",
    "METHOD_MANUAL",
    "ConditionCorrection",
    "CorrectionSummary",
    "applied_factors",
    "apply_sourced_override",
    "compute_corrected_fret",
]

_MOLECULES = "molecules"
_SETTINGS = "settings"
_CORRECTION_SETTINGS = "correction"

#: ``correction_method`` value — an absolute γ-corrected E from estimated α and γ.
METHOD_CORRECTED = "corrected"
#: ``correction_method`` value — corrected E from a manually entered α and/or γ.
METHOD_MANUAL = "manual"
#: ``correction_method`` value — total correction failure; retained/displayed as
#: apparent E because a required factor was withheld (PRD §7.2). Matches the PRD's
#: ``method = "apparent-E (corrections unavailable)"`` stamp.
METHOD_APPARENT_UNAVAILABLE = "apparent-E (corrections unavailable)"
#: ``correction_method`` value — apparent E shown by explicit user toggle even though
#: valid correction factors exist (distinct from total failure).
METHOD_APPARENT_TOGGLE = "apparent-E (user toggle)"

#: The ``correction_method`` values of a molecule that carries a correction: its E is
#: [`tether.fret.corrected_fret`][] with its applied ``/molecules.alpha`` and ``.gamma``. Every
#: other value, the ``""`` of a molecule no pass has stamped among them, means apparent E.
CORRECTED_METHODS: frozenset[str] = frozenset({METHOD_CORRECTED, METHOD_MANUAL})

#: ``/settings/correction`` ``source`` value — the accurate-FRET procedure tag.
CORRECTION_SOURCE = "accurate-fret"

#: Provenance-flag confidence for a molecule that carries a real correction vs one
#: that fell back to apparent E (see the module docstring — not a statistical CI).
_CONFIDENCE_CORRECTED = 1.0
_CONFIDENCE_APPARENT = 0.0


@dataclass(frozen=True)
class ConditionCorrection:
    """How the molecules of one condition were corrected in a pass (#624).

    Attributes
    ----------
    condition_id
        The ``/molecules.condition_id`` the molecules share (``""`` when unassigned).
    alpha
        The leakage α applied to the condition's examined molecules — its estimated
        factor or the manual one — or ``None`` when they carry no single finite α.
    gamma
        The condition's γ: the manual factor, else the median (the fallback) its γ pass
        stamped in ``/settings/gamma``, or ``None`` when there is none. Its molecules
        that qualified keep their own γ in ``/molecules.gamma``.
    alpha_source, gamma_source
        ``"manual"`` for an override, ``"estimated"`` for a stored factor, ``None`` when
        the factor is missing.
    alpha_manual, gamma_manual
        The manual values of the factor that the condition's molecules carry, when they carry
        more than one: two movies of one condition can take different overrides. The factor
        itself is then ``None``. Empty otherwise.
    n_molecules, n_corrected, n_manual, n_apparent
        As in [`CorrectionSummary`][], for this condition's molecules only.
    total_failure
        ``True`` when no molecule of the condition carries a correction (PRD §7.2).
    """

    condition_id: str
    alpha: float | None
    gamma: float | None
    alpha_source: str | None
    gamma_source: str | None
    n_molecules: int
    n_corrected: int
    n_manual: int
    n_apparent: int
    total_failure: bool
    alpha_manual: tuple[float, ...] = ()
    gamma_manual: tuple[float, ...] = ()


@dataclass(frozen=True)
class CorrectionSummary:
    """Outcome of a [`compute_corrected_fret`][] pass.

    Attributes
    ----------
    n_molecules
        Molecules examined (rows with a valid ``frame_range``).
    n_corrected
        Molecules stamped [`METHOD_CORRECTED`][] (absolute E from estimated α, γ).
    n_manual
        Molecules stamped [`METHOD_MANUAL`][] (a manual α/γ override was applied).
    n_apparent
        Molecules stamped an ``apparent-E`` method — total failure
        ([`METHOD_APPARENT_UNAVAILABLE`][]) or the user toggle
        ([`METHOD_APPARENT_TOGGLE`][]).
    total_failure
        ``True`` when **no** molecule carries a correction (``n_corrected +
        n_manual == 0``) — the whole project falls to apparent E (PRD §7.2). Also
        ``True`` for the degenerate empty project. **Note** this is also ``True``
        under ``apparent_e_only`` (nothing is corrected *by design*, not by
        failure): a consumer surfacing a "correction failed" banner must first
        check ``apparent_e_only`` and treat the deliberate-toggle case differently.
    apparent_e_only
        Whether the apparent-E toggle was in force for this pass.
    source
        Provenance tag stamped into ``/settings/correction``.
    conditions
        One [`ConditionCorrection`][] for each examined condition, in the order the
        condition first appears in ``/molecules`` (#624).
    override_condition_id
        The condition a manual override was applied to, or ``None`` without an override.
    failed_conditions
        The conditions of ``conditions`` that failed: every molecule of them that the pass
        records carries [`METHOD_APPARENT_UNAVAILABLE`][]. A condition kept in apparent E by
        choice, wholly or in part, is not one, though its ``total_failure`` is ``True``
        (#1769).
    """

    n_molecules: int
    n_corrected: int
    n_manual: int
    n_apparent: int
    total_failure: bool
    apparent_e_only: bool
    source: str
    conditions: tuple[ConditionCorrection, ...] = ()
    override_condition_id: str | None = None
    failed_conditions: tuple[str, ...] = ()


def applied_factors(
    alpha: float, gamma: float, correction_method: str
) -> tuple[float, float] | None:
    """Return the ``(α, γ)`` a molecule's corrected E applies, or ``None`` when it has none.

    The rule every reader of a stamped molecule follows (the module docstring): a molecule
    carries a valid correction when its ``correction_method`` is one of
    [`CORRECTED_METHODS`][], its α is finite, and its γ is finite and above 0, the same
    check that stamps it. Anything else — an apparent-E method, the ``""`` of a molecule no
    pass has stamped, or a factor that a later α or γ pass withheld — gives ``None``: the
    molecule's E is apparent E, never [`tether.fret.corrected_fret`][] over a missing or
    non-physical factor, which would be a blank or a meaningless trace (PRD §7.2).
    """
    if correction_method not in CORRECTED_METHODS:
        return None
    alpha, gamma = float(alpha), float(gamma)
    if not (np.isfinite(alpha) and np.isfinite(gamma) and gamma > 0.0):
        return None
    return alpha, gamma


def _app_version() -> str:
    """Best-effort Tether version for the provenance stamp (NFR-REPRO)."""
    try:
        from tether import __version__

        return str(__version__)
    except Exception:  # pragma: no cover - defensive; version is normally present
        return "0.0.0+unknown"


def compute_corrected_fret(
    project_path: str | Path,
    *,
    apparent_e_only: bool = False,
    alpha_override: float | None = None,
    gamma_override: float | None = None,
    write_guard: Callable[[], None] | None = None,
    movie_id: str | None = None,
    condition_id: str | None = None,
) -> CorrectionSummary:
    """Resolve + stamp each molecule's correction method and store the provenance.

    Decides, per analysable molecule, whether an absolute γ-corrected efficiency can
    be formed from the applied ``/molecules.alpha`` and ``/molecules.gamma`` — falling
    back to apparent E (never a NaN factor) when a factor was withheld — and writes
    ``/molecules.correction_method`` + ``/molecules.correction_confidence`` and the
    ``/settings/correction`` provenance group.

    Parameters
    ----------
    project_path
        The ``.tether`` project to update (opened ``r+``). Reads the applied factors
        the earlier passes wrote
        ([`compute_leakage_alpha`][tether.project.leakage.compute_leakage_alpha],
        [`compute_gamma`][tether.project.gamma.compute_gamma]); neither is *required* — a missing
        factor degrades that molecule to apparent E.
    apparent_e_only
        Force apparent E for every analysable molecule ([`METHOD_APPARENT_TOGGLE`][]),
        even where valid factors exist. Takes precedence over an override.
    alpha_override, gamma_override
        Manual per-condition factors. When given (and ``apparent_e_only`` is off), the
        value is written into the applied ``/molecules.alpha`` / ``/molecules.gamma``
        for every examined molecule of the condition ``condition_id`` names and the
        molecule is stamped [`METHOD_MANUAL`][]. A molecule of another condition stamped
        [`METHOD_APPARENT_TOGGLE`][] keeps that stamp (#1769).
        ``gamma_override`` must be ``> 0`` (a non-physical γ is rejected).
    condition_id
        The condition a manual override applies to (#624). Needed with an override when
        the pass examines more than one condition; with one it may be left out. It
        does not narrow the pass: every other condition is stamped from its own
        estimated factors. Ignored without an override.
    write_guard
        Optional caller-owned lock/lease check. With a guard, the complete
        ``/molecules`` update and ``/settings/correction`` stamp are written to a
        same-directory sibling project and published together by one final guarded
        atomic replace. Without a guard, the established in-place write path remains.
    movie_id
        Restrict the pass to the molecules of this ``/movies`` row; every other row
        is left untouched and is not counted. ``None`` (default) examines every
        molecule. A Deep-LASI acquisition appended to a project carries its own
        factors, which must not be stamped on the molecules already there (#347,
        ADR-0117). ``/settings/correction`` still records the latest pass.

    Returns
    -------
    CorrectionSummary
        Per-method counts + the ``total_failure`` flag, for logging / the batch runner.

    Raises
    ------
    ValueError
        If ``gamma_override`` is not strictly positive, or ``alpha_override`` /
        ``gamma_override`` is not finite; or if an override names no condition while the
        pass examines several, or names a condition with no examined molecule.
    """
    import h5py  # noqa: PLC0415

    if alpha_override is not None:
        alpha_override = float(alpha_override)
        if not np.isfinite(alpha_override):
            raise ValueError(f"alpha_override must be finite, got {alpha_override!r}")
    if gamma_override is not None:
        gamma_override = float(gamma_override)
        if not np.isfinite(gamma_override) or gamma_override <= 0.0:
            raise ValueError(
                f"gamma_override must be finite and strictly positive, got {gamma_override!r}"
            )

    path = Path(project_path)
    n_molecules = n_corrected = n_manual = n_apparent = 0

    with (
        guarded_project_write(path, write_guard=write_guard, label="correction") as write_path,
        h5py.File(write_path, "r+") as f,
    ):
        table = f[_MOLECULES][TABLE][:]  # full copy; only the correction columns mutate
        frame_range = table["frame_range"]
        alpha_col = table["alpha"]
        gamma_col = table["gamma"]

        # Whether a manual factor was supplied at all (depends only on the arguments).
        has_override = alpha_override is not None or gamma_override is not None

        in_scope = _rows_of_movie(table, movie_id)
        examined = [
            i
            for i in range(table.shape[0])
            # Another movie's molecule is outside this pass (#347); a row with no valid
            # native frames is not analysable. Both are left untouched.
            if in_scope[i] and int(frame_range[i][1]) > int(frame_range[i][0])
        ]
        ids = condition_ids(table)
        groups = group_by_condition(ids, examined)
        target = _override_condition(groups, condition_id) if has_override else None
        counts = {cond: [0, 0, 0] for cond in groups}  # corrected, manual, apparent
        # A condition's record covers all its molecules: a pass scoped to one movie adds the
        # rows of the condition's other movies, which it leaves as they were (#624).
        recorded = _recorded_rows(table, groups, in_scope, frame_range, ids)
        # The manual factors an earlier pass recorded that each condition's molecules still
        # carry: a later γ or leakage pass replaces them, and then the record lapses (#624).
        previous = _previous_conditions(f)
        held = {
            cond: _held_manual(table, rows, previous.get(cond)) for cond, rows in recorded.items()
        }
        # The molecules that carried an earlier manual factor into this pass.
        was_manual = {
            r
            for rows in recorded.values()
            for r in rows
            if _text(table["correction_method"][r]) == METHOD_MANUAL
        }

        for i in examined:
            n_molecules += 1
            # A manual factor applies to its condition only (#624).
            applies = has_override and ids[i] == target
            # A manual factor supplied earlier for another condition stays manual under a
            # pass that supplies one for this condition: a pass names one condition (#624).
            keeps_manual = (
                has_override
                and not applies
                and _text(table["correction_method"][i]) == METHOD_MANUAL
                and _carries_held(table, i, held[ids[i]])
            )
            # A molecule kept in apparent E by choice keeps that choice under a pass that
            # targets another condition: the pass names one condition (#1769).
            keeps_choice = (
                has_override
                and not applies
                and _text(table["correction_method"][i]) == METHOD_APPARENT_TOGGLE
            )

            # Effective applied factors: a manual override replaces the stored factor
            # (and is persisted below so /molecules stays the source of the applied
            # factor); otherwise the estimated /molecules value is used.
            eff_alpha = (
                alpha_override if applies and alpha_override is not None else float(alpha_col[i])
            )
            eff_gamma = (
                gamma_override if applies and gamma_override is not None else float(gamma_col[i])
            )
            factors_ok = np.isfinite(eff_alpha) and np.isfinite(eff_gamma) and eff_gamma > 0.0

            if apparent_e_only or keeps_choice:
                # An explicit request to view apparent E, made now or kept from an earlier
                # pass, wins over any available factor.
                method, confidence = METHOD_APPARENT_TOGGLE, _CONFIDENCE_APPARENT
                n_apparent += 1
                counts[ids[i]][2] += 1
            elif not factors_ok:
                # Total correction failure: a required factor was withheld (NaN
                # sentinel) or is non-physical → apparent E, never a NaN factor.
                method, confidence = METHOD_APPARENT_UNAVAILABLE, _CONFIDENCE_APPARENT
                n_apparent += 1
                counts[ids[i]][2] += 1
            elif applies or keeps_manual:
                method, confidence = METHOD_MANUAL, _CONFIDENCE_CORRECTED
                # Persist the manual factor as the effective applied factor.
                if applies and alpha_override is not None:
                    table["alpha"][i] = alpha_override
                if applies and gamma_override is not None:
                    table["gamma"][i] = gamma_override
                n_manual += 1
                counts[ids[i]][1] += 1
            else:
                method, confidence = METHOD_CORRECTED, _CONFIDENCE_CORRECTED
                n_corrected += 1
                counts[ids[i]][0] += 1

            table["correction_method"][i] = method
            table["correction_confidence"][i] = confidence

        if write_guard is not None:
            write_guard()
        f[_MOLECULES][TABLE][:] = table

        total_failure = (n_corrected + n_manual) == 0
        # The override is recorded as applied only where it changed at least one molecule
        # of its condition (``apparent_e_only`` or a missing other factor changes none).
        applied_target = target if target is not None and counts[target][1] > 0 else None
        for cond, rows in recorded.items():
            for r in rows[len(groups[cond]) :]:
                counts[cond][_COUNT_SLOT[_text(table["correction_method"][r])]] += 1
        failed = tuple(
            cond
            for cond, rows in recorded.items()
            if all(
                _text(table["correction_method"][r]) == METHOD_APPARENT_UNAVAILABLE for r in rows
            )
        )
        # The record keeps a manual factor that the molecules which brought it into this pass
        # still carry. A molecule this pass moved to apparent E no longer counts against it, and
        # nor does one this pass first made manual, which carries a factor of its own.
        held = {
            cond: _held_manual(table, [r for r in rows if r in was_manual], previous.get(cond))
            for cond, rows in recorded.items()
        }
        per_condition = _condition_corrections(
            f,
            table,
            held,
            recorded,
            counts,
            applied=applied_target,
            alpha_override=alpha_override,
            gamma_override=gamma_override,
        )
        if write_guard is not None:
            write_guard()
        _stamp_correction_settings(
            f,
            apparent_e_only=apparent_e_only,
            alpha_override=alpha_override,
            gamma_override=gamma_override,
            n_molecules=n_molecules,
            n_corrected=n_corrected,
            n_manual=n_manual,
            n_apparent=n_apparent,
            total_failure=total_failure,
            conditions=per_condition,
            # A pass scoped to one movie leaves the other conditions' records as they were.
            carried={c: e for c, e in previous.items() if c not in groups},
            order=list(dict.fromkeys(ids)),
            override_condition_id=applied_target,
        )

    return CorrectionSummary(
        n_molecules=n_molecules,
        n_corrected=n_corrected,
        n_manual=n_manual,
        n_apparent=n_apparent,
        total_failure=total_failure,
        apparent_e_only=apparent_e_only,
        source=CORRECTION_SOURCE,
        conditions=tuple(per_condition),
        override_condition_id=applied_target,
        failed_conditions=failed,
    )


def apply_sourced_override(
    project: Project,
    *,
    condition_id: str,
    gamma: float,
    source: str,
    actor: Actor,
    alpha: float | None = None,
    note: str = "",
    write_guard: Callable[[], None] | None = None,
) -> CorrectionSummary:
    """Apply a manual α and γ to one condition and record the sourced override, in one publish.

    The manual recovery from a correction failure (#361). The pass with the override
    ([`compute_corrected_fret`][] with ``alpha_override``, ``gamma_override`` and
    ``condition_id``) and the G03 transitions that record it are written to one staged copy
    of the project and published together, or not at all: no row claims a factor that no
    molecule carries, and no applied factor is left without its row. A pass in which no
    molecule of ``condition_id`` takes the values publishes nothing. The transitions, by
    ``actor``:

    * CALIBRATION_BLOCKED sends *sourced override* (to GAMMA_REVIEW).
    * GAMMA_REVIEW has no override edge, so it first sends *insufficient evidence*, the move
      a withheld factor makes there (ADR-0158), then the override.
    * BLEEDTHROUGH_REQUIRED sends *confirm bleedthrough factor* (to GAMMA_REVIEW).

    The override, or the confirmed factor, carries ``alpha``, ``gamma``, ``source`` and
    ``note`` in its row. While the pass leaves any condition failed
    ([`CorrectionSummary.failed_conditions`][tether.project.correct.CorrectionSummary]),
    *insufficient evidence* follows, naming those conditions: the project has one correction
    state, blocked while any condition's factor is withheld (ADR-0158). A condition kept in
    apparent E by choice keeps that stamp and does not block (#1769). Each *insufficient
    evidence* row carries a note of its own.

    ``project`` holds the single-writer lock: the publish is bound to its nonce and to the
    caller's ``write_guard``, and the project's transitions in this process wait meanwhile.

    Raises
    ------
    tether.project.correction_states.CorrectionTransitionError
        If the correction state is none of the three, before anything is written.
    tether.project.correction_states.CorrectionGuardError
        If ``source`` is blank, or ``alpha`` is missing in BLEEDTHROUGH_REQUIRED: nothing is
        published.
    ValueError
        If ``gamma`` is not finite and above 0 or ``alpha`` is not finite, as
        [`compute_corrected_fret`][] raises it, or if no molecule of ``condition_id`` takes the
        values (each needs a finite α, its own or ``alpha``): nothing is published.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock, before anything is written, or if the
        lock changes hands before the publish.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project import lock  # noqa: PLC0415

    states = cs.CorrectionState
    with cs._transition_lock(project.path):
        state = cs.read_correction_state(project.path).state
        if state not in {
            states.CALIBRATION_BLOCKED,
            states.GAMMA_REVIEW,
            states.BLEEDTHROUGH_REQUIRED,
        }:
            raise cs.CorrectionTransitionError(
                f"a sourced manual α and γ recover from a failure, not from the state {state}"
            )
        # The publish is bound to the writer lock held now, so the staged copy is used
        # even when the caller gives no guard of its own.
        epoch = cs._held_nonce(project)

        def guard() -> None:
            if cs._held_nonce(project) != epoch:
                raise lock.LockedError(lock.read_lock(project.path), path=project.lock_path)
            if write_guard is not None:
                write_guard()

        with guarded_project_write(project.path, write_guard=guard, label="override") as staged:
            if state is states.GAMMA_REVIEW:
                cs.send_event(
                    project,
                    cs.CorrectionEvent.INSUFFICIENT_EVIDENCE,
                    actor,
                    note="a condition stays in apparent E, so a sourced manual α and γ follow",
                    into=staged,
                )
            # The stage nests: the pass writes into the staged copy in place.
            summary = compute_corrected_fret(
                staged,
                alpha_override=alpha,
                gamma_override=gamma,
                condition_id=condition_id,
                write_guard=guard,
            )
            if summary.override_condition_id is None:
                raise ValueError(
                    f"no molecule of the condition {condition_id!r} took the manual values: "
                    "each needs a finite α, its own or the one given"
                )
            event = (
                cs.CorrectionEvent.CONFIRM_BLEEDTHROUGH
                if state is states.BLEEDTHROUGH_REQUIRED
                else cs.CorrectionEvent.OVERRIDE
            )
            cs.send_event(
                project,
                event,
                actor,
                alpha=alpha,
                gamma=gamma,
                source=source,
                note=note,
                into=staged,
            )
            withheld = summary.failed_conditions
            if withheld:
                named = ", ".join(repr(c) for c in withheld)
                cs.send_event(
                    project,
                    cs.CorrectionEvent.INSUFFICIENT_EVIDENCE,
                    actor,
                    note=f"the condition(s) {named} stay in apparent E",
                    into=staged,
                )
    return summary


def _override_condition(groups: dict[str, list[int]], condition_id: str | None) -> str | None:
    """Return the condition a manual override applies to, or refuse an ambiguous one (#624)."""
    if condition_id is None:
        if len(groups) > 1:
            raise ValueError(
                "a manual alpha or gamma applies to one condition, and this pass examines "
                f"{len(groups)}: name it with condition_id= (one of {sorted(groups)})"
            )
        return next(iter(groups), None)
    if condition_id not in groups:
        raise ValueError(
            f"condition_id {condition_id!r} has no molecule in this pass "
            f"(conditions: {sorted(groups)})"
        )
    return condition_id


def _condition_corrections(
    f: object,
    table: np.ndarray,
    held: dict[str, dict[str, tuple[float, ...]]],
    groups: dict[str, list[int]],
    counts: dict[str, list[int]],
    *,
    applied: str | None,
    alpha_override: float | None,
    gamma_override: float | None,
) -> list[ConditionCorrection]:
    """Return each condition's applied factors and counts, for the provenance (#624).

    ``held`` holds, for each condition, the manual factors the replaced
    ``/settings/correction`` recorded that its molecules still carry. A factor this pass does
    not supply keeps such a record, in ``target`` as in every other condition; a record whose
    factor a later γ or leakage pass replaced has lapsed and is not restored. ``applied`` is
    the condition whose molecules took this pass's override, if any did.
    """
    gamma_grp = f[_SETTINGS].get("gamma")  # type: ignore[index]
    stamped = read_conditions(gamma_grp)
    if stamped is not None:
        medians = {str(c["condition_id"]): c.get("gamma") for c in stamped}
    elif gamma_grp is not None and len(groups) == 1:
        # A γ pass from before #624 stamped one median, of the project's one condition.
        medians = {cond: finite_or_none(gamma_grp.attrs.get("gamma")) for cond in groups}
    else:
        medians = {}
    out: list[ConditionCorrection] = []
    for cond, rows in groups.items():
        corrected, n_manual, apparent = counts[cond]
        # An override is recorded only where it was applied: a molecule missing the other
        # factor stays on apparent E and keeps its factors as they were.
        manual = cond == applied
        values = np.unique(np.asarray(table["alpha"][rows], dtype=np.float64))
        alpha = finite_or_none(values[0]) if values.size == 1 else None
        alpha_source = "manual" if manual and alpha_override is not None else None
        if alpha_source == "manual":
            # The molecules that took the override carry it, also when others of the
            # condition could not take it and keep their own α.
            alpha = float(alpha_override)  # type: ignore[arg-type]
        if alpha_source is None and alpha is not None:
            alpha_source = "estimated"
        if manual and gamma_override is not None:
            gamma, gamma_source = float(gamma_override), "manual"
        else:
            median = medians.get(cond)
            gamma = finite_or_none(median) if median is not None else None
            gamma_source = "estimated" if gamma is not None else None
        manual_values: dict[str, tuple[float, ...]] = {"alpha": (), "gamma": ()}
        if n_manual:
            supplied = {"alpha": alpha_override, "gamma": gamma_override}
            for name, kept in held[cond].items():
                values = set(kept)
                if manual and supplied[name] is not None:
                    values.add(float(supplied[name]))  # type: ignore[arg-type]
                manual_values[name] = tuple(sorted(values))
            if manual_values["alpha"]:
                alpha, alpha_source = _one_or_none(manual_values["alpha"]), "manual"
            if manual_values["gamma"]:
                gamma, gamma_source = _one_or_none(manual_values["gamma"]), "manual"
        out.append(
            ConditionCorrection(
                condition_id=cond,
                alpha=alpha,
                gamma=gamma,
                alpha_source=alpha_source,
                gamma_source=gamma_source,
                n_molecules=len(rows),
                n_corrected=corrected,
                n_manual=n_manual,
                n_apparent=apparent,
                total_failure=(corrected + n_manual) == 0,
                alpha_manual=manual_values["alpha"] if len(manual_values["alpha"]) > 1 else (),
                gamma_manual=manual_values["gamma"] if len(manual_values["gamma"]) > 1 else (),
            )
        )
    return out


def _one_or_none(values: tuple[float, ...]) -> float | None:
    """Return the one manual value, or ``None`` when a condition carries several."""
    return values[0] if len(values) == 1 else None


#: Which per-condition count a stamped ``correction_method`` adds to: corrected, manual, apparent.
_COUNT_SLOT = {
    METHOD_CORRECTED: 0,
    METHOD_MANUAL: 1,
    METHOD_APPARENT_UNAVAILABLE: 2,
    METHOD_APPARENT_TOGGLE: 2,
}


def _recorded_rows(
    table: np.ndarray,
    groups: dict[str, list[int]],
    in_scope: np.ndarray,
    frame_range: np.ndarray,
    ids: list[str],
) -> dict[str, list[int]]:
    """Return each examined condition's rows, then its stamped rows this pass leaves out.

    The rows left out are those of the condition's other movies under a ``movie_id``-scoped
    pass that an earlier pass stamped. An unscoped pass leaves none out.
    """
    recorded = {cond: list(rows) for cond, rows in groups.items()}
    for r in range(table.shape[0]):
        if in_scope[r] or ids[r] not in recorded:
            continue
        if int(frame_range[r][1]) <= int(frame_range[r][0]):
            continue
        if _text(table["correction_method"][r]) in _COUNT_SLOT:
            recorded[ids[r]].append(r)
    return recorded


def _previous_conditions(f: object) -> dict[str, dict[str, object]]:
    """Return the per-condition record of the ``/settings/correction`` this pass replaces."""
    group = f[_SETTINGS].get(_CORRECTION_SETTINGS)  # type: ignore[index]
    return {str(c["condition_id"]): c for c in read_conditions(group) or []}


def _held_manual(
    table: np.ndarray, rows: list[int], previous: dict[str, object] | None
) -> dict[str, tuple[float, ...]]:
    """Return the manual values ``previous`` recorded that the condition's manual rows carry.

    The rows are those of the condition stamped [`METHOD_MANUAL`][]. A recorded value holds
    while at least one of them carries it: an override reaches only the molecules that have
    both factors, a later override of the other factor can make the rest manual with a factor
    of their own, and two movies of one condition can take different overrides. A γ or
    leakage pass rewrites the factor of every molecule of the condition, and then the value
    lapses.
    """
    held: dict[str, tuple[float, ...]] = {}
    if previous is None:
        return held
    manual_rows = [r for r in rows if _text(table["correction_method"][r]) == METHOD_MANUAL]
    for name in ("alpha", "gamma"):
        if previous.get(f"{name}_source") != "manual":
            continue
        listed = previous.get(f"{name}_manual") or [previous.get(name)]
        recorded = [float(v) for v in listed if v is not None]  # type: ignore[union-attr]
        carried = np.asarray(table[name][manual_rows], dtype=np.float64)
        values = tuple(v for v in recorded if np.any(carried == v))
        if values:
            held[name] = values
    return held


def _carries_held(table: np.ndarray, row: int, held: dict[str, tuple[float, ...]]) -> bool:
    """Return whether ``row`` still carries one of its condition's held manual values."""
    return any(float(table[name][row]) in values for name, values in held.items())


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _rows_of_movie(table: np.ndarray, movie_id: str | None) -> np.ndarray:
    """Return a boolean mask of the ``/molecules`` rows a ``movie_id``-scoped pass covers."""
    if movie_id is None:
        return np.ones(table.shape[0], dtype=bool)
    ids = table["movie_id"]
    return np.array(
        [(v.decode("utf-8") if isinstance(v, bytes) else str(v)) == movie_id for v in ids],
        dtype=bool,
    )


def _stamp_correction_settings(
    f: object,
    *,
    apparent_e_only: bool,
    alpha_override: float | None,
    gamma_override: float | None,
    n_molecules: int,
    n_corrected: int,
    n_manual: int,
    n_apparent: int,
    total_failure: bool,
    conditions: list[ConditionCorrection] | None = None,
    override_condition_id: str | None = None,
    carried: dict[str, dict[str, object]] | None = None,
    order: list[str] | None = None,
) -> None:
    """Write the ``/settings/correction`` provenance group (additive; recomputable).

    Mirrors ``/settings/gamma``: an additive child of the frozen ``/settings``
    container recording how E is to be computed (NFR-REPRO). Overwritten on each pass
    so the stamp always reflects the latest computation. NaN is the honest "not set"
    marker for an absent override (an HDF5 float attr has no ``None``).
    """
    settings = f[_SETTINGS]  # type: ignore[index]
    if _CORRECTION_SETTINGS in settings:
        del settings[_CORRECTION_SETTINGS]
    grp = settings.create_group(_CORRECTION_SETTINGS, track_order=True)
    grp.attrs["app_version"] = _app_version()
    grp.attrs["source"] = CORRECTION_SOURCE
    grp.attrs["apparent_e_only"] = bool(apparent_e_only)
    grp.attrs["alpha_override"] = (
        float(alpha_override) if alpha_override is not None else float("nan")
    )
    grp.attrs["gamma_override"] = (
        float(gamma_override) if gamma_override is not None else float("nan")
    )
    grp.attrs["n_molecules"] = int(n_molecules)
    grp.attrs["n_corrected"] = int(n_corrected)
    grp.attrs["n_manual"] = int(n_manual)
    grp.attrs["n_apparent"] = int(n_apparent)
    grp.attrs["total_failure"] = bool(total_failure)
    # Additive (#624): the condition an override applied to (absent when none), and each
    # condition's factors and counts, in a form #926 extends with a source and a version.
    if override_condition_id is not None:
        grp.attrs["override_condition_id"] = override_condition_id
    entries: dict[str, dict[str, object]] = {}
    for c in conditions or []:
        entry: dict[str, object] = {
            "condition_id": c.condition_id,
            "alpha": c.alpha,
            "alpha_source": c.alpha_source,
            "gamma": c.gamma,
            "gamma_source": c.gamma_source,
            "n_molecules": c.n_molecules,
            "n_corrected": c.n_corrected,
            "n_manual": c.n_manual,
            "n_apparent": c.n_apparent,
            "total_failure": c.total_failure,
        }
        # Only when the condition's molecules carry several manual values of a factor.
        if c.alpha_manual:
            entry["alpha_manual"] = list(c.alpha_manual)
        if c.gamma_manual:
            entry["gamma_manual"] = list(c.gamma_manual)
        entries[c.condition_id] = entry
    for cond, entry in (carried or {}).items():
        entries.setdefault(cond, entry)
    # In the order the conditions first appear in /molecules; a record of a condition no
    # molecule holds any more is dropped.
    ordered = [entries[c] for c in (order or list(entries)) if c in entries]
    write_conditions(grp, ordered)
    grp.attrs["created_utc"] = datetime.now(UTC).isoformat()
