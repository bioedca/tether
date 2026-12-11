# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The correction pass of an open project, as the application runs it (#360, PRD §7.2).

[`run_correction_pass`][] runs
[`compute_corrected_fret`][tether.project.correct.compute_corrected_fret] over the whole
project: it stamps each molecule's ``correction_method`` and ``correction_confidence`` from
the applied ``/molecules.alpha`` and ``/molecules.gamma`` and writes the
``/settings/correction`` provenance. It adds no override. The one manual α and γ the
application takes is the recovery from a total correction failure below
([`apply_override`][]); the review pages of #930 build on it.

**The correction states (G03, #925).** The pass is not an event of the state machine, and
it sends none: the event it belongs to, *apply correction version*, applies a frozen
correction version, and those versions are #929. So the pass is allowed only where it
cannot change the state or what was reviewed ([`PASS_STATES`][]), and
[`correction_pass_refusal`][] says why in every other state:

* APPARENT_REVIEW is the start state of a project that holds no factor. The provenance
  group the pass writes is a stored factor record, so after the pass the project would
  read as GAMMA_REVIEW with no transition that says who moved it (ADR-0131 §6).
* CALIBRATION_APPROVED is where *apply correction version* runs (#929).
* In CORRECTED_REVIEW and ANALYSIS_READY the corrected data are under review or in a
  review snapshot; a pass would change them behind the review (#931).

In the four states that remain the project already holds a stored state, or a stored factor
record, so the provenance the pass rewrites leaves the state as it was. The pass re-reads
the state before it writes, so a state that changed since the window read it refuses the
pass too.

**Manual factors.** A pass with no override stamps a valid molecule ``corrected``, never
``manual``, and writes ``NaN`` for the two overrides of ``/settings/correction``. On a project
whose factors a person supplied, that would relabel the supplied factors as estimated and
drop the manual proposal of GAMMA_REVIEW. A project re-corrected per movie (a Deep-LASI
acquisition appended with factors of its own, ADR-0117) cannot take one project-wide
override back either. So the pass is refused while any molecule is stamped ``manual`` or
``/settings/correction`` holds a finite override ([`manual_factor_refusal`][]).

**A total correction failure (#361).** When no molecule of a condition carries a
correction, that condition stays in apparent E with the method
``apparent-E (corrections unavailable)`` stamped, and the application shows a banner with
two recovery actions: load a donor-only sample, or enter a manual α and γ for the condition
with their source. [`correction_failure`][] reads whether the banner is due. It is the view
of CALIBRATION_BLOCKED (G03), shown in that state whatever the molecules carry, and of
BLEEDTHROUGH_REQUIRED and GAMMA_REVIEW when a condition has failed: every molecule of it
with frames carries that method. GAMMA_REVIEW is there because a pass sends no event: a
pass, or ``tether batch``, that corrected nothing leaves a project in its start state,
GAMMA_REVIEW, and that is where the failure is met in practice. The molecules decide, not
the provenance record of the last pass: a pass scoped to one movie, as for an appended
acquisition, carries the other conditions' records as an earlier pass wrote them. A
molecule kept in apparent E by choice (``apparent-E (user toggle)``) is no failure.

[`apply_override`][] is the manual recovery. It refuses, and writes nothing, unless
[`override_refusal`][] passes: a recorded failure, a condition that failed, a finite
γ above 0, a finite α (required in BLEEDTHROUGH_REQUIRED and wherever a molecule of the
condition has none) and a source text. A condition that did not fail is refused, a
corrected one or one kept in apparent E by choice among them (#1769): the recovery is for
the failure, and a manual factor for any condition stays the pass with an override of the
how-to *Apply corrections*, step 3. Then it runs the pass with the override for that
condition, which stamps its molecules ``manual`` and leaves a molecule of another condition
kept in apparent E by choice as it is, and stores the values and the source in the
transition row of the event that leaves the state:

* CALIBRATION_BLOCKED sends *sourced override* (to GAMMA_REVIEW).
* GAMMA_REVIEW has no override edge, so it first sends *insufficient evidence*, the move a
  withheld factor makes there (ADR-0158), then the override.
* BLEEDTHROUGH_REQUIRED sends *confirm bleedthrough factor*, whose guard is the same α
  valid and sourced (to GAMMA_REVIEW).

The project has one correction state, so while another condition has still failed the
override is followed by *insufficient evidence*, and the project stays
CALIBRATION_BLOCKED until that condition gets its values too. Otherwise it ends in
GAMMA_REVIEW with the manual factor as its proposal. The pass and its transitions are
written to one staged copy of the project and published together, or not at all
([`apply_sourced_override`][tether.project.correct.apply_sourced_override]): a pass or an
event that fails changes nothing, no row claims a factor that no molecule carries, and the
banner offers the entry again. Loading a donor-only sample sends nothing: the sample is new
evidence only once a pass reads it.

**The corrected view** (#362). The corrected side of the apparent/corrected toggle of the
trace dock and the population histogram is a view, not a pass, and it writes nothing.
[`corrected_view_refusal`][] says whether a correction state allows it: from CALIBRATION_APPROVED
on, while the approval holds (PRD §7.2, ADR-0136), and in no other state.

These functions are not registered service commands themselves. ``tether correct run`` and
``tether correct override`` (#656) are their routes, registered in
[`tether.services.correction_commands`][], and ``tether batch`` runs the same pass as its
correct stage. The module imports the core only when it runs (ADR-0100).
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from tether.services.base import RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable
    from os import PathLike

    from tether.project.core import Project
    from tether.project.correct import CorrectionSummary

__all__ = [
    "DONOR_DYE",
    "FAILURE_STATES",
    "PASS_STATES",
    "CorrectionFailure",
    "CorrectionPassResult",
    "apply_override",
    "correction_conditions",
    "correction_failure",
    "correction_pass_refusal",
    "correction_state_name",
    "corrected_view_refusal",
    "donor_only_dye",
    "manual_factor_refusal",
    "override_refusal",
    "pass_refusal",
    "run_correction_pass",
]

#: The correction states (G03) in which the pass may run, by name.
PASS_STATES: frozenset[str] = frozenset(
    {
        "BLEEDTHROUGH_REQUIRED",
        "GAMMA_REVIEW",
        "CALIBRATION_BLOCKED",
        "CALIBRATION_STALE",
    }
)

#: Why the pass is refused in each other state; the text completes "… because …".
_REFUSALS: dict[str, str] = {
    "APPARENT_REVIEW": (
        "the project holds no correction factor yet, and a pass here would move it to "
        "GAMMA_REVIEW with no recorded transition; finish the initial curation first"
    ),
    "CALIBRATION_APPROVED": (
        "the approved factors are applied by the step apply correction version (#929), "
        "not by this pass"
    ),
    "CORRECTED_REVIEW": (
        "the corrected traces are under review, and a pass would change them behind the review"
    ),
    "ANALYSIS_READY": (
        "the corrected traces are in a finished review, and a pass would change them "
        "behind it; edit the analysis windows or the curation to reopen the review"
    ),
}


@dataclasses.dataclass(frozen=True)
class CorrectionPassResult:
    """The outcome of one [`run_correction_pass`][].

    ``summary`` is the [`CorrectionSummary`][tether.project.correct.CorrectionSummary] the
    pass returned, and ``state`` the name of the correction state after it.
    """

    summary: CorrectionSummary
    state: str


def correction_state_name(path: str | PathLike[str]) -> str:
    """Return the name of the project's correction state (G03), read with no lock."""
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415

    return read_correction_state(path).state.value


def correction_pass_refusal(state: str) -> str | None:
    """Return why the pass may not run in the correction state ``state``, else ``None``."""
    if state in PASS_STATES:
        return None
    why = _REFUSALS.get(state, "the pass is not defined for this state")
    return f"the correction state is {state}, and {why}"


def corrected_view_refusal(state: str) -> str | None:
    """Return why corrected E may not be shown in the correction state ``state``, else ``None``.

    The corrected view is available in each state of
    [`APPROVAL_IN_FORCE`][tether.project.correction_states.APPROVAL_IN_FORCE]:
    CALIBRATION_APPROVED, CORRECTED_REVIEW and ANALYSIS_READY (PRD §7.2, #362). In every other
    state, CALIBRATION_STALE among them, the reason names the state; apparent E stays
    available in all of them. A corrected *analysis set* is a stricter matter, frozen only in
    ANALYSIS_READY
    ([`require_analysis_mode`][tether.project.correction_states.require_analysis_mode]).
    """
    from tether.project.correction_states import APPROVAL_IN_FORCE  # noqa: PLC0415

    if state in {approved.value for approved in APPROVAL_IN_FORCE}:
        return None
    return (
        f"corrected E needs an approved correction, and the correction state is {state}; "
        "apparent E stays available"
    )


def manual_factor_refusal(path: str | PathLike[str]) -> str | None:
    """Return why the pass would lose manual-factor provenance, else ``None`` (a read).

    The pass is refused while a molecule is stamped
    [`METHOD_MANUAL`][tether.project.correct.METHOD_MANUAL] or ``/settings/correction``
    records a finite ``alpha_override`` or ``gamma_override``.
    """
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.correct import METHOD_MANUAL  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        methods = f["molecules"][TABLE]["correction_method"]
        n_manual = sum(
            1
            for m in methods
            if (m.decode("utf-8") if isinstance(m, bytes) else str(m)) == METHOD_MANUAL
        )
        stamp = f["settings"].get("correction")
        overrides = (
            []
            if stamp is None
            else [
                name
                for name in ("alpha_override", "gamma_override")
                if name in stamp.attrs and np.isfinite(float(stamp.attrs[name]))
            ]
        )
    if not n_manual and not overrides:
        return None
    if n_manual:
        held = f"{n_manual} molecule{'s' if n_manual != 1 else ''} carry a manual α or γ"
    else:
        held = "the last correction pass recorded a manual α or γ"
    return (
        f"{held}, and this pass would relabel the supplied factors as estimated; run the "
        "pass with the same overrides instead (how-to Apply corrections, step 3)"
    )


def pass_refusal(path: str | PathLike[str]) -> str | None:
    """Return why the pass may not run on the project at ``path`` now, else ``None``.

    It is [`correction_pass_refusal`][] of the present state, then
    [`manual_factor_refusal`][]; both are reads with no lock.
    """
    return correction_pass_refusal(correction_state_name(path)) or manual_factor_refusal(path)


def run_correction_pass(
    path: str | PathLike[str],
    *,
    apparent_e_only: bool = False,
    write_guard: Callable[[], None] | None = None,
) -> CorrectionPassResult:
    """Run the correction pass over the project at ``path`` and return its outcome.

    ``apparent_e_only`` keeps every molecule in apparent E by choice
    ([`METHOD_APPARENT_TOGGLE`][tether.project.correct.METHOD_APPARENT_TOGGLE]).
    ``write_guard`` is the caller's check of its writer lock; with it, the pass writes a
    sibling copy and publishes it in one guarded atomic replace. The caller holds the
    single-writer lock. Raises [`RequestRefused`][tether.services.base.RequestRefused],
    and writes nothing, when [`pass_refusal`][] read now refuses the pass.
    """
    from tether.project.correct import compute_corrected_fret  # noqa: PLC0415

    refusal = pass_refusal(path)
    if refusal is not None:
        raise RequestRefused(f"the correction pass is not available: {refusal}")
    summary = compute_corrected_fret(path, apparent_e_only=apparent_e_only, write_guard=write_guard)
    return CorrectionPassResult(summary=summary, state=correction_state_name(path))


# --- a total correction failure and its manual recovery (#361) ---------------------------------

#: The correction states (G03) in which a total correction failure is shown and recovered
#: from, by name: CALIBRATION_BLOCKED always, the other two when the last pass recorded one.
FAILURE_STATES: frozenset[str] = frozenset(
    {"BLEEDTHROUGH_REQUIRED", "GAMMA_REVIEW", "CALIBRATION_BLOCKED"}
)

_BLOCKED = "CALIBRATION_BLOCKED"
_BLEEDTHROUGH = "BLEEDTHROUGH_REQUIRED"


@dataclasses.dataclass(frozen=True)
class CorrectionFailure:
    """A total correction failure that a project records, as [`correction_failure`][] reads it.

    Attributes
    ----------
    state
        The name of the correction state (G03), one of [`FAILURE_STATES`][].
    conditions
        The conditions that failed, in the order they first appear in ``/molecules``: every
        molecule of them with frames carries the method ``apparent-E (corrections
        unavailable)``, so none carries a correction or was kept in apparent E by choice.
        Empty in CALIBRATION_BLOCKED when no condition failed.
    every_molecule
        Whether every condition with frames failed, so that no molecule of the project
        carries a correction. A pass scoped to one movie that corrected none of its molecules
        leaves it ``False`` while a molecule of another movie stays corrected.
    key
        Names this reading of the failure: it changes with each correction pass and each
        transition, so a banner dismissed for one failure shows again for the next.
    """

    state: str
    conditions: tuple[str, ...]
    every_molecule: bool
    key: str


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _failed_conditions(path: str | PathLike[str]) -> tuple[tuple[str, ...], bool, str]:
    """Return the failed conditions, whether they are every condition, and the pass's time.

    A condition has failed when every molecule of it with frames carries
    [`METHOD_APPARENT_UNAVAILABLE`][tether.project.correct.METHOD_APPARENT_UNAVAILABLE]. The
    molecules decide rather than ``/settings/correction``, whose records can be older than
    the molecules they describe: a pass scoped to one movie carries the other conditions'
    records as an earlier pass wrote them, an apparent-E-by-choice pass among them, and a
    pass from before #624 records no condition at all. A project with no correction pass
    records no failure, and the time is ``""``.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.correct import METHOD_APPARENT_UNAVAILABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        stamp = f["settings"].get("correction")
        if stamp is None:
            return (), False, ""
        created = _text(stamp.attrs.get("created_utc", ""))
        table = f["molecules"][TABLE][()]
    methods: dict[str, set[str]] = {}
    for row in table:
        first, last = (int(v) for v in row["frame_range"])
        if last > first:
            methods.setdefault(_text(row["condition_id"]), set()).add(
                _text(row["correction_method"])
            )
    failed = tuple(c for c, seen in methods.items() if seen == {METHOD_APPARENT_UNAVAILABLE})
    return failed, bool(failed) and len(failed) == len(methods), created


def correction_failure(path: str | PathLike[str]) -> CorrectionFailure | None:
    """Return the total correction failure the project at ``path`` records, else ``None``.

    It is due in CALIBRATION_BLOCKED, and in BLEEDTHROUGH_REQUIRED or GAMMA_REVIEW when a
    condition has failed: every molecule of it with frames carries the method
    ``apparent-E (corrections unavailable)``. A read with no lock.
    """
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415

    status = read_correction_state(path)
    state = status.state.value
    if state not in FAILURE_STATES:
        return None
    conditions, every, created = _failed_conditions(path)
    if state != _BLOCKED and not conditions:
        return None
    last = "" if status.last is None else status.last.timestamp
    return CorrectionFailure(
        state=state, conditions=conditions, every_molecule=every, key=f"{state}|{created}|{last}"
    )


def correction_conditions(path: str | PathLike[str]) -> tuple[str, ...]:
    """Return the conditions a correction pass examines, in first-seen order (a read).

    They are the ``condition_id`` of each molecule with frames, as the pass groups them:
    ``""`` is the condition of molecules that carry none.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        table = f["molecules"][TABLE][()]
    seen: dict[str, None] = {}
    for row in table:
        first, last = (int(v) for v in row["frame_range"])
        if last > first:
            seen.setdefault(_text(row["condition_id"]), None)
    return tuple(seen)


def _condition_lacks_alpha(path: str | PathLike[str], condition_id: str) -> bool:
    """Return whether a molecule with frames of ``condition_id`` has no finite α (a read)."""
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        table = f["molecules"][TABLE][()]
    return any(
        int(row["frame_range"][1]) > int(row["frame_range"][0])
        and _text(row["condition_id"]) == condition_id
        and not np.isfinite(float(row["alpha"]))
        for row in table
    )


def _finite(value: float | None) -> bool:
    import math  # noqa: PLC0415

    return value is not None and math.isfinite(float(value))


def override_refusal(
    path: str | PathLike[str],
    *,
    condition_id: str,
    alpha: float | None,
    gamma: float | None,
    source: str,
) -> str | None:
    """Return why the manual α and γ may not be applied now, else ``None`` (a read).

    They need a recorded failure ([`correction_failure`][]), a ``condition_id`` among its
    failed ``conditions``, a finite ``gamma`` above 0, a finite ``alpha`` when one is given,
    and a ``source`` that is not blank. ``alpha`` may be left out only where every molecule
    of the condition already carries a finite α, and not in BLEEDTHROUGH_REQUIRED, whose way
    out is a sourced α. The text completes "… because …".
    """
    if not _finite(gamma) or float(gamma) <= 0.0:
        return f"γ must be a finite number above 0, and {gamma!r} is not (a non-physical γ)"
    if alpha is not None and not _finite(alpha):
        return f"α must be a finite number, and {alpha!r} is not"
    if not source.strip():
        return "the values need a source: name the sample or the calibration they come from"
    state = correction_state_name(path)
    if state not in FAILURE_STATES:
        return (
            f"the correction state is {state}, and a manual α and γ recover only from a "
            f"failure, in {', '.join(sorted(FAILURE_STATES))}"
        )
    failure = correction_failure(path)
    if failure is None:
        return "the project records no correction failure, so there is nothing to recover from"
    if condition_id not in failure.conditions:
        if not failure.conditions:
            return (
                "no condition failed, so this recovery has no condition to take the values; "
                "a manual α and γ for a condition is the pass with an override (how-to Apply "
                "corrections, step 3)"
            )
        failed = ", ".join(repr(c) for c in failure.conditions)
        return (
            f"the condition {condition_id!r} did not fail, and this recovery takes values "
            f"only for a condition that failed ({failed}); a manual α and γ for another "
            "condition is the pass with an override (how-to Apply corrections, step 3)"
        )
    if alpha is None and state == _BLEEDTHROUGH:
        return f"the correction state is {state}, so give the leakage factor α with its source"
    if alpha is None and _condition_lacks_alpha(path, condition_id):
        return "a molecule of this condition has no leakage factor α, so give α too"
    return None


def apply_override(
    project: Project,
    *,
    condition_id: str,
    alpha: float | None,
    gamma: float,
    source: str,
    write_guard: Callable[[], None] | None = None,
) -> CorrectionPassResult:
    """Apply a manual α and γ to one condition, the recovery from a correction failure.

    [`override_refusal`][], read now, must pass, or this raises
    [`RequestRefused`][tether.services.base.RequestRefused] and writes nothing. Then it is
    [`apply_sourced_override`][tether.project.correct.apply_sourced_override], by the person
    ([`Actor.person`][tether.project.correction_states.Actor.person]): the pass with the
    override for ``condition_id`` and the transitions that record ``alpha``, ``gamma`` and
    ``source``, published together or not at all. ``project`` holds the single-writer lock;
    ``write_guard`` is the caller's check of it, as for [`run_correction_pass`][].

    The check, the publish and the read of the state after it run under one hold of the lock
    that serializes the project's transitions in this process. A second call that shares
    ``project`` waits, then checks the state the first one left, so it is refused when the
    first left no failure to recover from, or left the condition it names recovered while
    another condition still fails (#1769). A read of the state that fails after the publish
    (an ``OSError``) does not undo it: the result then gives the state that the published
    transitions end in.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project.correct import apply_sourced_override  # noqa: PLC0415

    path = project.path
    with cs._transition_lock(path):
        refusal = override_refusal(
            path, condition_id=condition_id, alpha=alpha, gamma=gamma, source=source
        )
        if refusal is not None:
            raise RequestRefused(f"the manual α and γ are not available: {refusal}")
        summary = apply_sourced_override(
            project,
            condition_id=condition_id,
            alpha=alpha,
            gamma=float(gamma),
            source=source.strip(),
            actor=cs.Actor.person(),
            note=f"manual α and γ for the condition {condition_id!r}, from the "
            "correction-failure banner",
            write_guard=write_guard,
        )
        try:
            state = correction_state_name(path)
        except OSError:
            state = _state_after_override(summary)
    return CorrectionPassResult(summary=summary, state=state)


def _state_after_override(summary: CorrectionSummary) -> str:
    """Return the state the transitions of a published override end in.

    [`apply_sourced_override`][tether.project.correct.apply_sourced_override] leaves the
    project in GAMMA_REVIEW, or in CALIBRATION_BLOCKED when *insufficient evidence* follows
    because a condition of the pass has still failed.
    """
    return _BLOCKED if summary.failed_conditions else "GAMMA_REVIEW"


#: The donor of Tether's FRET pair: a donor-only sample is a Cy3-only one (PRD Appendix B).
DONOR_DYE = "Cy3"


def donor_only_dye(name: str) -> str:
    """Return the donor dye when a movie's file name marks a donor-only sample, else ``""``.

    The marker (``Cy3_only``, ``Cy3 only`` or ``Cy3only``) is how Tether tells a donor-only
    sample from a FRET movie. It counts only as a part of its own, set off by underscores or
    spaces: ``WCBN_Cy3_only_001.tif`` carries it, ``WCBN_Cy3_only-001.tif`` does not. It is
    the ``dye`` of the condition key
    ([`parse_filename`][tether.io.filename.parse_filename]), so the sample gets a condition
    of its own. A name without it is read as a FRET movie, and an acceptor-only marker
    (``Cy5_only``) gives ``""`` too: α cannot be measured on an acceptor-only sample.
    """
    from tether.io.filename import parse_filename  # noqa: PLC0415

    dye = parse_filename(name).key.dye
    return dye if dye.casefold() == DONOR_DYE.casefold() else ""
