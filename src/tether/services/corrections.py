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
of CALIBRATION_BLOCKED (G03), shown in that state whatever the last pass recorded, and of
BLEEDTHROUGH_REQUIRED and GAMMA_REVIEW when the last pass recorded a condition none of
whose molecules carries a correction. GAMMA_REVIEW is there because a pass sends no event:
a pass, or ``tether batch``, that corrected nothing leaves a project in its start state,
GAMMA_REVIEW, and that is where the failure is met in practice. A pass that kept apparent E
by choice is no failure.

[`apply_override`][] is the manual recovery. It refuses, and writes nothing, unless
[`override_refusal`][] passes: a recorded failure, a condition of the project, a finite
γ above 0, a finite α (required in BLEEDTHROUGH_REQUIRED and wherever a molecule of the
condition has none) and a source text. Then it runs the pass with the override for that
condition, which stamps its molecules ``manual``, and stores the values and the source in
the transition row of the event that leaves the state:

* CALIBRATION_BLOCKED sends *sourced override* (to GAMMA_REVIEW).
* GAMMA_REVIEW has no override edge, so it first sends *insufficient evidence*, the move a
  withheld factor makes there (ADR-0158), then the override.
* BLEEDTHROUGH_REQUIRED sends *confirm bleedthrough factor*, whose guard is the same α
  valid and sourced (to GAMMA_REVIEW).

The project has one correction state, so while another condition is still in apparent E
the override is followed by *insufficient evidence*, and the project stays
CALIBRATION_BLOCKED until that condition gets its values too. Otherwise it ends in
GAMMA_REVIEW with the manual factor as its proposal. As for a γ contributor decision, only
the move to a state that cannot be approved goes before the pass, and the move back goes
after it is published: a pass that fails leaves the project blocked (or in
BLEEDTHROUGH_REQUIRED), no row claims a factor that no molecule carries, and the banner
offers the entry again. Loading a donor-only sample sends nothing: the sample is new
evidence only once a pass reads it.

Like [`tether.services.sources`][], this is not a registered service command: it has no
command-line subcommand (``tether batch`` runs the same pass as its correct stage). The
command-line route of the manual factors is ``tether correct`` (#656), still to come. It
imports the core only when it runs (ADR-0100).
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
_GAMMA_REVIEW = "GAMMA_REVIEW"


@dataclasses.dataclass(frozen=True)
class CorrectionFailure:
    """A total correction failure that a project records, as [`correction_failure`][] reads it.

    Attributes
    ----------
    state
        The name of the correction state (G03), one of [`FAILURE_STATES`][].
    conditions
        The conditions the last correction pass left wholly in apparent E, in the order they
        first appear in ``/molecules``: none of their molecules carries a correction. Empty in
        CALIBRATION_BLOCKED when the last pass recorded none.
    every_molecule
        Whether the last pass left every molecule it examined in apparent E.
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
    """Return what the last pass recorded: the failed conditions, every molecule, its time.

    A pass that kept apparent E by choice, or examined no molecule, records no failure. A
    pass from before #624 records no conditions; its failure is then of every molecule, and
    of the conditions of the molecules it examined.
    """
    import h5py  # noqa: PLC0415

    from tether.project._condition_scope import read_conditions  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        stamp = f["settings"].get("correction")
        if stamp is None:
            return (), False, ""
        attrs = stamp.attrs
        created = _text(attrs.get("created_utc", ""))
        if bool(attrs.get("apparent_e_only", False)) or int(attrs.get("n_molecules", 0)) <= 0:
            return (), False, created
        every = bool(attrs.get("total_failure", False))
        recorded = read_conditions(stamp)
    if recorded is None:
        return (correction_conditions(path) if every else ()), every, created
    failed = tuple(
        str(c["condition_id"])
        for c in recorded
        if c.get("total_failure") and int(c.get("n_molecules", 0) or 0) > 0
    )
    return failed, every, created


def correction_failure(path: str | PathLike[str]) -> CorrectionFailure | None:
    """Return the total correction failure the project at ``path`` records, else ``None``.

    It is due in CALIBRATION_BLOCKED, and in BLEEDTHROUGH_REQUIRED or GAMMA_REVIEW when the
    last correction pass left a condition wholly in apparent E. A read with no lock.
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

    They need a recorded failure ([`correction_failure`][]), a ``condition_id`` of the
    project ([`correction_conditions`][]), a finite ``gamma`` above 0, a finite ``alpha``
    when one is given, and a ``source`` that is not blank. ``alpha`` may be left out only
    where every molecule of the condition already carries a finite α, and not in
    BLEEDTHROUGH_REQUIRED, whose way out is a sourced α. The text completes "… because …".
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
    if correction_failure(path) is None:
        return "the last correction pass left no condition in apparent E, so nothing failed"
    if condition_id not in correction_conditions(path):
        return f"no molecule with frames has the condition {condition_id!r}"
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

    [`override_refusal`][], read now, must pass, and ``project`` must hold the single-writer
    lock; otherwise this raises and writes nothing. In GAMMA_REVIEW it then sends
    *insufficient evidence*, so the project cannot be approved while the pass runs. It runs
    [`compute_corrected_fret`][tether.project.correct.compute_corrected_fret] with the override
    for ``condition_id``, and only once that pass is published sends the event that leaves
    the blocked state, by the person
    ([`Actor.person`][tether.project.correction_states.Actor.person]), with ``alpha``,
    ``gamma`` and ``source`` in its transition row. While another condition is still in
    apparent E it sends *insufficient evidence* again: the project has one correction state,
    blocked while any condition's factor is withheld (ADR-0158). ``write_guard`` is the
    caller's check of the lock, as for [`run_correction_pass`][].

    Raises
    ------
    tether.services.base.RequestRefused
        If [`override_refusal`][] gives a reason, before anything is written.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock, before anything is written, or if the
        lock changes hands before the pass is published.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project import lock  # noqa: PLC0415
    from tether.project.correct import compute_corrected_fret  # noqa: PLC0415

    path = project.path
    # The transitions of this project wait while the state is read, the pass runs and the
    # events are sent, as for a γ contributor decision, so no other transition lands in
    # between (the lock is reentrant for send_event).
    with cs._transition_lock(path):
        refusal = override_refusal(
            path, condition_id=condition_id, alpha=alpha, gamma=gamma, source=source
        )
        if refusal is not None:
            raise RequestRefused(f"the manual α and γ are not available: {refusal}")
        failure = correction_failure(path)
        if failure is None:  # override_refusal has just read one; a writer removed it since
            raise RequestRefused("the manual α and γ are not available: nothing failed")
        # The writer lock must be held, and be this writer's, before anything is written:
        # the pass is bound to its nonce, as each event is, and to the caller's guard.
        epoch = cs._held_nonce(project)

        def guard() -> None:
            if cs._held_nonce(project) != epoch:
                raise lock.LockedError(lock.read_lock(path), path=project.lock_path)
            if write_guard is not None:
                write_guard()

        actor = cs.Actor.person()
        if failure.state == _GAMMA_REVIEW:
            # A move to a state that cannot be approved goes before the write (ADR-0158), as
            # for a γ contributor decision: a pass that fails then leaves the project blocked.
            cs.send_event(
                project,
                cs.CorrectionEvent.INSUFFICIENT_EVIDENCE,
                actor,
                note=f"the last correction pass left {_named(failure.conditions)} in apparent E",
            )
        summary = compute_corrected_fret(
            path,
            alpha_override=alpha,
            gamma_override=float(gamma),
            condition_id=condition_id,
            write_guard=guard,
        )
        # The move back goes after the write, so no event claims a factor that no molecule
        # carries. Its guard holds: override_refusal checked the same values.
        note = (
            f"manual α and γ for the condition {condition_id!r}, from the correction-failure banner"
        )
        event = (
            cs.CorrectionEvent.CONFIRM_BLEEDTHROUGH
            if failure.state == _BLEEDTHROUGH
            else cs.CorrectionEvent.OVERRIDE
        )
        cs.send_event(
            project,
            event,
            actor,
            alpha=alpha,
            gamma=float(gamma),
            source=source.strip(),
            note=note,
        )
        # One state for the project: it stays blocked while a condition is in apparent E.
        left = correction_failure(path)
        if left is not None and left.state == _GAMMA_REVIEW:
            cs.send_event(
                project,
                cs.CorrectionEvent.INSUFFICIENT_EVIDENCE,
                actor,
                note=f"{_named(left.conditions)} still in apparent E after the manual α and γ",
            )
        return CorrectionPassResult(summary=summary, state=correction_state_name(path))


def _named(conditions: tuple[str, ...]) -> str:
    """Name conditions in a transition note, as ``the condition(s) 'a', 'b'``."""
    return "the condition(s) " + ", ".join(repr(c) for c in conditions)


#: The donor of Tether's FRET pair: a donor-only sample is a Cy3-only one (PRD Appendix B).
DONOR_DYE = "Cy3"


def donor_only_dye(name: str) -> str:
    """Return the donor dye when a movie's file name marks a donor-only sample, else ``""``.

    The marker (``Cy3_only``, ``Cy3 only`` or ``Cy3only``) is how Tether tells a donor-only
    sample from a FRET movie: it is the ``dye`` of the condition key
    ([`parse_filename`][tether.io.filename.parse_filename]), so the sample gets a condition
    of its own. A name without it is read as a FRET movie, and an acceptor-only marker
    (``Cy5_only``) gives ``""`` too: α cannot be measured on an acceptor-only sample.
    """
    from tether.io.filename import parse_filename  # noqa: PLC0415

    dye = parse_filename(name).key.dye
    return dye if dye.casefold() == DONOR_DYE.casefold() else ""
