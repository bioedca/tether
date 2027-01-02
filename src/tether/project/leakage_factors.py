# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The bleedthrough factor α of each condition, as a record with a source and a version (#926).

G03 has the state BLEEDTHROUGH_REQUIRED, "source and confirm the condition's leakage factor
α", and its way out, *confirm bleedthrough factor*, has the guard "valid and has a source"
(PRD §7.2). The factor that a leakage pass or a manual override stores (``/molecules.alpha``,
``/settings/leakage``) is a number with no record of where it came from. This module keeps
that record:

* ``/settings/leakage_factors`` holds one row for each act on the factor of a condition. A
  ``set`` row is one **version**: the ``condition_id``, the ``version`` (1, 2, … for each
  condition), the value ``alpha``, its ``source`` (one of [`SOURCES`][]: measured on a
  donor-only sample, estimated from the data, from the literature, or entered by hand), a
  ``reference`` text for the source, who set it (``by``, ``actor``) and when. A ``confirm``
  row confirms one version: it repeats the version's value, source and reference, and says
  who confirmed it and when.
* Each value that is set is a new version, so a change of a confirmed factor never changes
  the confirmed version, and every version stays readable ([`read_leakage_factors`][]).
  Setting the value, source and reference that the latest version holds makes no new
  version.
* A re-key or merge of conditions
  ([`rekey_condition`][tether.project.conditions.rekey_condition]) is an evidence change for
  its destination (#1770). When the latest version of the destination is confirmed, the
  re-key adds a new version with the same value, source and reference, set by the person who
  re-keyed, so the factor of the destination is missing until that version is confirmed. The
  records of the old id stay under it, and nothing is carried over. The correction state
  follows the re-key as it follows a factor write (below, #1786).

**The confirm rule** ([`confirm_problem`][]). A version can be confirmed only when its α is
finite and in ``[0, LEAKAGE_CEILING]``, and it has a source: one of [`SOURCES`][] and a
reference text that is not blank. The ceiling is the registered leakage acceptance ceiling of
PRD §11.2 ([`LEAKAGE_CEILING`][tether.fret.leakage.LEAKAGE_CEILING]), the range the tail
estimator accepts for one trace; this module adds no tunable. Only the latest version of a
condition can be confirmed. A confirmation is also one row of ``/settings/approvals``, the
step ``alpha.confirm`` with the condition as its subject and the evidence of its report
([`tether.project.approvals`][]), written in the same write as the ``confirm`` row.

**The order of a confirmation's two rows is for recovery, not atomicity.** HDF5 ``r+`` is not
transactional. The approval is appended first and flushed, then the ``confirm`` row, so a
process that dies between them leaves at worst an approval with no ``confirm`` row, which
confirms nothing, never a confirmed factor with no approval. An error in the write removes
both rows again; when the factor rows cannot be removed, the approval stays with them.

**A confirmation's two rows pair by who and when (#1788).** The ``confirm`` row carries the
``by``, ``actor`` and ``timestamp`` of its approval, so no field is added to either dataset.
[`find_approval`][tether.project.approvals.find_approval] returns an ``alpha.confirm``
approval only when it pairs with the ``confirm`` row of a confirmed version, so an approval
that a crash left alone is never read as the approval of the condition's factor. A retry of
that confirmation by the same person on the same evidence writes no second approval: when the
latest ``alpha.confirm`` approval of the condition is newer than every factor row of it and
repeats the retry's ``by``, ``actor`` and report, the retry writes only the factor rows,
stamped with that approval's ``timestamp``, so the two pair. A retry on other evidence or by
another person appends its own approval, and the first stays unpaired.

**The correction state (#925).** The factor of a condition is *missing* while its latest
version is absent or not confirmed ([`missing_leakage_factors`][]). When this module sends
*confirm bleedthrough factor* or *calculate again*, their guard reads the record: a missing
factor holds the project in BLEEDTHROUGH_REQUIRED and leads CALIBRATION_STALE back there.

* A confirmation in BLEEDTHROUGH_REQUIRED sends *confirm bleedthrough factor* (to
  GAMMA_REVIEW) after the write, once no condition of the project has a missing factor. A
  confirmation that writes nothing sends it too, so a retry sends an event that failed.
* [`calculate_again`][] leaves CALIBRATION_STALE by the factors that the record holds: to
  BLEEDTHROUGH_REQUIRED while a factor is missing, otherwise to GAMMA_REVIEW.
* A write after approval changes the frozen evidence. It is refused in CALIBRATION_APPROVED;
  in CORRECTED_REVIEW and ANALYSIS_READY it sends the evidence-change event before the
  write, so the state is CALIBRATION_STALE. Every text that the write stores is checked
  first, so a text that the store cannot encode is refused before the event. The event's
  note names the change requested, and names a version only when it confirms one that the
  record already holds, so a write that still fails after it (a full disk) leaves no note
  that names a version the record does not hold.
* G03 has no edge from GAMMA_REVIEW or CALIBRATION_BLOCKED back to BLEEDTHROUGH_REQUIRED. A
  new version there must be confirmed in the same write, and a version set without its
  confirmation is refused.
* Every re-key leaves the factor of its destination missing, so it takes the rules of a write
  that leaves a version unconfirmed, as the maintainer decided on #1786: it is refused in
  CALIBRATION_APPROVED, and in CORRECTED_REVIEW and ANALYSIS_READY the evidence-change event,
  by the person who re-keys, goes before the re-key writes, with a note that names the
  re-key requested. In GAMMA_REVIEW and CALIBRATION_BLOCKED its unconfirmed version may wait:
  the approval refuses while a factor is missing (#1761).

The record does not decide every state. A scope with no transition starts in GAMMA_REVIEW when
the project holds ``/settings/leakage``, ``/settings/gamma`` or ``/settings/correction``
(ADR-0131 §6), so any leakage, γ or correction pass that runs before the first transition gives
that start, also one that withheld α. Such a project can have a missing factor, and G03 has no
edge from GAMMA_REVIEW to BLEEDTHROUGH_REQUIRED. The guards of
[`send_event`][tether.project.correction_states.send_event] read the values that the caller
passes, not this record (ADR-0131 §2): *confirm bleedthrough factor* sent by another caller
does not read it, and the guard of *approve* reads γ alone. The approval reads it before it
sends *approve*: it is refused, naming each condition, while a factor is missing (#1761), or
while a molecule with frames carries an α that is not exactly its condition's confirmed α
(#1795), and it freezes the latest record of each condition in its correction version
([`tether.project.correction_versions`][], #929).

The record does not apply a factor and changes no formula. ``/molecules.alpha`` keeps the value
that the leakage pass or a manual override gave it, and the leakage correction of PRD
Appendix B.2, ``I_A,corr = I_A* − α·I_D*``, is unchanged. A frozen correction version applies
the α each molecule carries at the approval and freezes the latest record beside it (#929).
The approval holds only while each such α is exactly the record's, so the record's source is
the source of the applied α (#1795). The way out of a refusal is the record's α as a manual α
override and then the γ pass again, or a confirmed record of the applied α. The α that γ was
measured with is the ``alpha`` of each γ contributor row, which an α override after the γ pass
does not change. The symbol is Tether's α of Appendix B.1: MASH-FRET calls it ``bt`` and
Deep-LASI ``β``.

``/settings/leakage_factors`` is a lazily created, append-only compound dataset under the
frozen ``/settings`` container, as ``/settings/approvals`` is (ADR-0126), so ``SCHEMA_VERSION``
does not change and a project without it reads as having no record. Each write needs the
single-writer lock retained by the [`Project`][tether.project.core.Project] handle; a read takes
no lock.
"""

from __future__ import annotations

import dataclasses
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from tether.fret.leakage import LEAKAGE_CEILING
from tether.project.correction_states import Actor

if TYPE_CHECKING:
    from tether.project.approvals import Approval
    from tether.project.core import Project
    from tether.project.correction_states import CorrectionStatus

__all__ = [
    "FACTORS_DTYPE",
    "SOURCES",
    "SOURCE_DONOR_ONLY",
    "SOURCE_ESTIMATED",
    "SOURCE_LITERATURE",
    "SOURCE_MANUAL",
    "UNASSIGNED_SUBJECT",
    "LeakageFactor",
    "approval_subject",
    "calculate_again",
    "confirm_leakage_factor",
    "confirm_problem",
    "current_leakage_factors",
    "leakage_factor",
    "missing_leakage_factors",
    "read_leakage_factors",
    "set_leakage_factor",
]

_SETTINGS = "settings"
_MOLECULES = "molecules"
_DATASET = "leakage_factors"
_SET = "set"
_CONFIRM = "confirm"
_STEP = "alpha.confirm"  # the approval step of ADR-0102 that confirms α

#: ``source`` of a factor measured on a donor-only sample (PRD Appendix B.2, primary route).
SOURCE_DONOR_ONLY = "donor-only-sample"
#: ``source`` of a factor estimated from the data, such as the post-acceptor-bleach tail.
SOURCE_ESTIMATED = "estimated"
#: ``source`` of a factor taken from the literature.
SOURCE_LITERATURE = "literature"
#: ``source`` of a factor that a person entered by hand.
SOURCE_MANUAL = "manual"

#: The four sources of a bleedthrough factor, and no other.
SOURCES: tuple[str, ...] = (SOURCE_DONOR_ONLY, SOURCE_ESTIMATED, SOURCE_LITERATURE, SOURCE_MANUAL)

#: The approval subject of the condition whose ``condition_id`` is empty (unassigned).
UNASSIGNED_SUBJECT = "(unassigned)"


def _str() -> object:
    import h5py  # noqa: PLC0415

    return h5py.string_dtype(encoding="utf-8")


#: ``/settings/leakage_factors``: one row for each ``set`` or ``confirm`` of a factor.
FACTORS_DTYPE = np.dtype(
    [
        ("condition_id", _str()),
        ("version", "<i4"),
        ("action", _str()),
        ("alpha", "<f8"),
        ("source", _str()),
        ("reference", _str()),
        ("by", _str()),
        ("actor", _str()),
        ("timestamp", _str()),
        ("app_version", _str()),
    ]
)


@dataclass(frozen=True)
class LeakageFactor:
    """One version of the bleedthrough factor of a condition (a read).

    ``set_by`` and ``set_at`` say who set this version and when (UTC, ISO 8601), and
    ``app_version`` which Tether wrote it. ``confirmed_by`` and ``confirmed_at`` say who
    confirmed it and when; they are ``None`` and ``""`` while the version is not confirmed.
    """

    condition_id: str
    version: int
    alpha: float
    source: str
    reference: str
    set_by: Actor
    set_at: str
    app_version: str
    confirmed_by: Actor | None = None
    confirmed_at: str = ""

    @property
    def confirmed(self) -> bool:
        """Whether a ``confirm`` row confirms this version."""
        return self.confirmed_by is not None

    @property
    def problem(self) -> str | None:
        """Why this version cannot be confirmed ([`confirm_problem`][]), or ``None``."""
        return confirm_problem(self.alpha, self.source, self.reference)


def confirm_problem(alpha: float, source: str, reference: str) -> str | None:
    """Return why a factor cannot be confirmed, or ``None`` when it can (the confirm rule).

    A factor can be confirmed when ``alpha`` is finite and in ``[0, LEAKAGE_CEILING]``,
    ``source`` is one of [`SOURCES`][] and ``reference`` is not blank.
    """
    problems = []
    value = float(alpha)
    if not (math.isfinite(value) and 0.0 <= value <= LEAKAGE_CEILING):
        problems.append(
            f"the factor {value!r} is outside the valid range [0, {LEAKAGE_CEILING}] "
            "(the leakage acceptance ceiling, PRD §11.2)"
        )
    if source not in SOURCES:
        problems.append(f"it has no source (one of: {', '.join(SOURCES)})")
    elif not reference.strip():
        problems.append(f"its source {source!r} has no reference text")
    return "; ".join(problems) or None


def approval_subject(condition_id: str) -> str:
    """Return the subject of the ``alpha.confirm`` approval of ``condition_id``.

    It is the condition id itself, and [`UNASSIGNED_SUBJECT`][] for the condition whose id
    is empty, since an approval needs a subject.
    """
    return condition_id or UNASSIGNED_SUBJECT


# --- reads ------------------------------------------------------------------------------------


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _rows(f: object) -> np.ndarray:
    settings = f.get(_SETTINGS)  # type: ignore[attr-defined]
    if settings is None or _DATASET not in settings:
        return np.zeros(0, dtype=FACTORS_DTYPE)
    return settings[_DATASET][()]


def _versions(rows: np.ndarray) -> list[LeakageFactor]:
    """Return each version that ``rows`` set, in order, with the confirmation that names it.

    A ``confirm`` row counts only when its value, source and reference are those of the
    version it names.
    """
    versions: dict[tuple[str, int], LeakageFactor] = {}
    for row in rows:
        key = (_text(row["condition_id"]), int(row["version"]))
        values = (float(row["alpha"]), _text(row["source"]), _text(row["reference"]))
        actor = Actor(_text(row["by"]), _text(row["actor"]))
        stamp = _text(row["timestamp"])
        action = _text(row["action"])
        if action == _SET and key not in versions:
            versions[key] = LeakageFactor(
                *key, *values, set_by=actor, set_at=stamp, app_version=_text(row["app_version"])
            )
        elif action == _CONFIRM and key in versions:
            version = versions[key]
            if not version.confirmed and (version.alpha, version.source, version.reference) == (
                values
            ):
                versions[key] = dataclasses.replace(version, confirmed_by=actor, confirmed_at=stamp)
    return list(versions.values())


def read_leakage_factors(path: str | Path, condition_id: str | None = None) -> list[LeakageFactor]:
    """Return every version of ``condition_id``, or of every condition, oldest first (a read).

    A project with no ``/settings/leakage_factors`` has no version.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        versions = _versions(_rows(f))
    if condition_id is None:
        return versions
    return [v for v in versions if v.condition_id == condition_id]


def current_leakage_factors(path: str | Path) -> dict[str, LeakageFactor]:
    """Return the latest version of each condition that has one (a read)."""
    latest: dict[str, LeakageFactor] = {}
    for version in read_leakage_factors(path):
        if (
            version.condition_id not in latest
            or version.version > latest[version.condition_id].version
        ):
            latest[version.condition_id] = version
    return latest


def estimate_is_outdated(path: str | Path, condition_id: str) -> bool:
    """Return whether the molecules of ``condition_id`` changed after the leakage pass (a read).

    The stored estimate of a condition is the one of the molecules that the pass read. A merge
    or a re-key into the condition after the pass, or a count of molecules with frames that the
    pass did not see, makes it an estimate of other molecules. ``False`` with no stored
    estimate of the condition.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project._condition_scope import condition_ids, read_conditions  # noqa: PLC0415
    from tether.project.conditions import read_condition_audit  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        stamp = f[_SETTINGS].get("leakage")
        entries = {str(c["condition_id"]): c for c in read_conditions(stamp) or []}
        if condition_id not in entries:
            return False
        estimated = datetime.fromisoformat(_text(stamp.attrs["created_utc"]))
        table = f["molecules"][TABLE][()]
    ids = condition_ids(table)
    framed = [int(end) > int(start) for start, end in table["frame_range"]]
    if sum(c == condition_id for c, ok in zip(ids, framed, strict=True) if ok) != int(
        entries[condition_id]["n_molecules"]  # type: ignore[call-overload]
    ):
        return True
    return any(
        _text(event["to_condition_id"]) == condition_id
        and datetime.fromisoformat(_text(event["timestamp"])) >= estimated
        for event in read_condition_audit(path)
    )


def leakage_factor(path: str | Path, condition_id: str) -> LeakageFactor | None:
    """Return the latest version of the factor of ``condition_id``, or ``None`` (a read)."""
    return current_leakage_factors(path).get(condition_id)


def _conditions(path: str | Path) -> list[str]:
    """Return the ``condition_id`` of the molecules, each once, in first-seen order (``""`` too)."""
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        molecules = f.get(_MOLECULES)
        if molecules is None or TABLE not in molecules:
            return []
        ids = [_text(v) for v in molecules[TABLE]["condition_id"]]
    return list(dict.fromkeys(ids))


def missing_leakage_factors(path: str | Path) -> list[str]:
    """Return the conditions whose factor is missing, in ``/molecules`` order (a read).

    A factor is missing for a condition of the molecules when its latest version is absent or
    not confirmed. While this list is not empty, a confirmation through this module sends no
    *confirm bleedthrough factor* and [`calculate_again`][] goes to BLEEDTHROUGH_REQUIRED. It is
    a read and moves no state: a project in another state can have a missing factor (module
    docstring), and an approval of the factors is refused while it is not empty
    ([`tether.project.correction_versions`][], #1761).
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        return _missing_in(f)


def _missing_in(f: object) -> list[str]:
    """Return [`missing_leakage_factors`][] read from the open project file ``f``."""
    from tether.io.schema import TABLE  # noqa: PLC0415

    molecules = f.get(_MOLECULES)  # type: ignore[attr-defined]
    if molecules is None or TABLE not in molecules:
        return []
    conditions = dict.fromkeys(_text(v) for v in molecules[TABLE]["condition_id"])
    latest: dict[str, LeakageFactor] = {}
    for version in _versions(_rows(f)):
        if (
            version.condition_id not in latest
            or version.version > latest[version.condition_id].version
        ):
            latest[version.condition_id] = version
    return [c for c in conditions if c not in latest or not latest[c].confirmed]


def _confirmations(path: str | Path) -> set[tuple[str, str, str, str]]:
    """Return ``(subject, by, actor, timestamp)`` of the approval of each confirmed version.

    Each item names the ``alpha.confirm`` approval that the counted ``confirm`` row of a
    confirmed version pairs with (module docstring, #1788). ``approvals.find_approval`` reads
    it; it is a read.
    """
    return {
        (approval_subject(v.condition_id), v.confirmed_by.by, v.confirmed_by.name, v.confirmed_at)
        for v in read_leakage_factors(path)
        if v.confirmed_by is not None
    }


def _interrupted_approval(
    path: Path, condition_id: str, attempt: Approval, rows: np.ndarray
) -> Approval | None:
    """Return the approval a write left without its factor rows, when ``attempt`` repeats it.

    That is the latest ``alpha.confirm`` approval of the condition, when its ``by``, ``actor``,
    recipe and report are those of ``attempt`` and it is newer than every factor row of the
    condition in ``rows``, so no ``confirm`` row pairs with it (module docstring, #1788). Otherwise
    ``None``, and the retry appends ``attempt``.
    """
    from tether.project import approvals  # noqa: PLC0415

    subject = approval_subject(condition_id)
    last = next(
        (
            a
            for a in reversed(approvals.read_approvals(path))
            if (a.step, a.subject) == (_STEP, subject)
        ),
        None,
    )
    if last is None or (last.by, last.actor, last.recipe_sha256, dict(last.report)) != (
        attempt.by,
        attempt.actor,
        attempt.recipe_sha256,
        dict(attempt.report),
    ):
        return None
    try:
        when = datetime.fromisoformat(last.timestamp)
        stamps = [
            datetime.fromisoformat(_text(row["timestamp"]))
            for row in rows
            if _text(row["condition_id"]) == condition_id
        ]
        newer = all(stamp < when for stamp in stamps)
    except (TypeError, ValueError):  # a time this module did not write: append a new approval
        return None
    return last if newer else None


# --- the correction state ---------------------------------------------------------------------


def _source_text(factor: LeakageFactor) -> str:
    return f"{factor.source}: {factor.reference}"


def _guard_values(path: Path) -> tuple[float | None, str, str]:
    """Return the α, the source text and the note that the bleedthrough guard reads.

    The α and the source are those of the first condition when no factor is missing, else
    ``None`` and ``""``. The note names each confirmed version, or each missing factor.
    """
    conditions = _conditions(path)
    latest = current_leakage_factors(path)
    missing = [c for c in conditions if c not in latest or not latest[c].confirmed]
    if not conditions:
        return None, "", "the project has no molecule, so no bleedthrough factor"
    if missing:
        names = ", ".join(approval_subject(c) for c in missing)
        return None, "", f"bleedthrough factor missing or not confirmed: {names}"
    versions = ", ".join(f"{approval_subject(c)} version {latest[c].version}" for c in conditions)
    first = latest[conditions[0]]
    return first.alpha, _source_text(first), f"confirmed bleedthrough factors: {versions}"


def _send_confirmation(project: Project, actor: Actor, factor: LeakageFactor) -> None:
    """Send *confirm bleedthrough factor* in BLEEDTHROUGH_REQUIRED once no factor is missing."""
    from tether.project import correction_states as cs  # noqa: PLC0415

    if cs.read_correction_state(project.path).state is not cs.CorrectionState.BLEEDTHROUGH_REQUIRED:
        return
    alpha, _, note = _guard_values(project.path)
    if alpha is None:
        return
    cs.send_event(
        project,
        cs.CorrectionEvent.CONFIRM_BLEEDTHROUGH,
        actor,
        alpha=factor.alpha,
        source=_source_text(factor),
        note=note,
    )


def calculate_again(project: Project, actor: Actor) -> CorrectionStatus:
    """Send *calculate again* with the factors that the record holds, and return the status.

    G03 leaves CALIBRATION_STALE to BLEEDTHROUGH_REQUIRED when the bleedthrough factor is
    missing or not valid, otherwise to GAMMA_REVIEW. The guard reads the record: while
    [`missing_leakage_factors`][] is not empty it reads no α, so the state becomes
    BLEEDTHROUGH_REQUIRED; otherwise it reads the confirmed factor of the first condition.
    The transition's note names each confirmed version or each missing factor.

    Raises
    ------
    tether.project.correction_states.CorrectionTransitionError
        Outside CALIBRATION_STALE, unless *calculate again* made the present state.
    tether.project.lock.LockedError
        If this handle does not hold the project's writer lock.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415

    with cs._transition_lock(project.path):
        alpha, source, note = _guard_values(project.path)
        return cs.send_event(
            project, cs.CorrectionEvent.RECALCULATE, actor, alpha=alpha, source=source, note=note
        )


# --- writes -----------------------------------------------------------------------------------


def _check_value(alpha: float, source: str, reference: str) -> tuple[float, str, str]:
    """Return the value, source and reference to store; refuse what can never be stored."""
    try:
        value = float(alpha)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"a bleedthrough factor is a number, not {alpha!r}") from exc
    if not math.isfinite(value):
        raise ValueError(f"a bleedthrough factor must be a finite number, not {value!r}")
    if source not in ("", *SOURCES):
        raise ValueError(
            f"unknown source {source!r} of a bleedthrough factor (known: {', '.join(SOURCES)})"
        )
    return value, source, reference.strip()


def set_leakage_factor(
    project: Project,
    condition_id: str,
    *,
    alpha: float,
    source: str,
    reference: str = "",
    actor: Actor,
    confirm: bool = False,
    report: str | Path | None = None,
    recipe: tuple[str, int] | None = None,
) -> LeakageFactor:
    """Set the bleedthrough factor of ``condition_id``, and confirm it with ``confirm``.

    ``source`` is one of [`SOURCES`][], or ``""`` for a factor with no source yet, which
    cannot be confirmed. A value, source and reference that differ from the latest version
    make a new version; the same three write no version. With ``confirm`` the version is
    confirmed in the same write ([`confirm_leakage_factor`][]): the factor must meet the
    confirm rule ([`confirm_problem`][]), and ``report`` is the evidence of its
    ``alpha.confirm`` approval. ``recipe`` is the SHA-256 and the version of the recipe whose run
    asked for the confirmation, which the approval records (ADR-0102 §4). Returns the latest
    version after the call.

    The correction state follows the change (module docstring): a write is refused in
    CALIBRATION_APPROVED, a new version without its confirmation is refused in GAMMA_REVIEW
    and CALIBRATION_BLOCKED, and in CORRECTED_REVIEW and ANALYSIS_READY the evidence-change
    event goes before the write. A confirmation in BLEEDTHROUGH_REQUIRED sends *confirm
    bleedthrough factor* once no factor is missing.

    Raises
    ------
    ValueError
        If ``alpha`` is not a finite number, ``source`` is not known, a confirmation is
        asked for a factor that the confirm rule refuses or with no readable report, or a
        text to store is not valid UTF-8 or holds a NUL character. Nothing is written, and
        no event is sent.
    KeyError
        If no molecule of the project has ``condition_id``.
    tether.project.correction_states.CorrectionTransitionError
        In a state that does not take the change, before anything is written.
    tether.project.lock.LockedError
        If this handle does not retain the project's writer lock, before anything is written,
        or if the lock changes hands during the write.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415

    value = _check_value(alpha, source, reference)
    if confirm:
        problem = confirm_problem(*value)
        if problem is not None:
            raise ValueError(f"the bleedthrough factor cannot be confirmed: {problem}")
    with cs._transition_lock(project.path):
        return _record(
            project,
            condition_id,
            actor,
            value=value,
            version=None,
            confirm=confirm,
            report=report,
            recipe=recipe,
        )


def confirm_leakage_factor(
    project: Project,
    condition_id: str,
    *,
    version: int,
    actor: Actor,
    report: str | Path,
) -> LeakageFactor:
    """Confirm the stored ``version`` of the factor of ``condition_id`` and return it.

    The version must be the latest one of the condition and meet the confirm rule
    ([`confirm_problem`][]). The ``confirm`` row and one ``alpha.confirm`` approval with the
    evidence ``report`` are written in one write; a version that is already confirmed
    writes nothing. The correction state follows as [`set_leakage_factor`][] says.

    Raises
    ------
    ValueError
        If the version is not the latest one, the confirm rule refuses it, the report is
        not readable, or a text to store is not valid UTF-8 or holds a NUL character.
        Nothing is written, and no event is sent.
    KeyError
        If no molecule of the project has ``condition_id``.
    tether.project.correction_states.CorrectionTransitionError
        In a state that does not take the change, before anything is written.
    tether.project.lock.LockedError
        If this handle does not retain the project's writer lock.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415

    with cs._transition_lock(project.path):
        return _record(
            project,
            condition_id,
            actor,
            value=None,
            version=int(version),
            confirm=True,
            report=report,
        )


def _record(
    project: Project,
    condition_id: str,
    actor: Actor,
    *,
    value: tuple[float, str, str] | None,
    version: int | None,
    confirm: bool,
    report: str | Path | None,
    recipe: tuple[str, int] | None = None,
) -> LeakageFactor:
    """Write a version, its confirmation, or both, under the transition lock of the project."""
    import h5py  # noqa: PLC0415

    from tether.project import approvals, lock  # noqa: PLC0415

    nonce = project._assert_held_lock()
    held = project._held_lock
    assert held is not None  # established by _assert_held_lock
    path = project.path
    if condition_id not in _conditions(path):
        raise KeyError(f"no molecule of the project has the condition {condition_id!r}")
    latest = leakage_factor(path, condition_id)
    target = latest  # the stored version this call confirms or leaves as it is
    if value is None:
        if latest is None or latest.version != version:
            stored = "no version" if latest is None else f"the latest version is {latest.version}"
            raise ValueError(
                f"only the latest version of a factor can be confirmed; {stored} of "
                f"{approval_subject(condition_id)}, not {version}"
            )
    elif latest is None or (latest.alpha, latest.source, latest.reference) != value:
        target = None
    if confirm:
        if report is None:
            raise ValueError("a confirmation of a bleedthrough factor needs its report")
        if target is not None and target.problem is not None:
            raise ValueError(f"the bleedthrough factor cannot be confirmed: {target.problem}")
    if target is not None and (target.confirmed or not confirm):
        if confirm:  # nothing to write; a retry still sends an event that failed
            _send_confirmation(project, actor, target)
        return target

    number = target.version if target is not None else (latest.version + 1 if latest else 1)
    alpha, source, reference = (
        value if target is None else (target.alpha, target.source, target.reference)
    )
    approval = (
        approvals._new_approval(
            step=_STEP,
            subject=approval_subject(condition_id),
            by=actor.by,
            actor=actor.name,
            report=report,
            recipe_sha256=recipe[0] if recipe is not None else "",
            recipe_version=recipe[1] if recipe is not None else 0,
        )
        if confirm
        else None
    )
    interrupted = None
    if approval is not None:
        with h5py.File(path, "r") as f:
            rows = _rows(f)
        interrupted = _interrupted_approval(path, condition_id, approval, rows)
        approval = interrupted or approval
    # Every text the write stores is checked before the evidence-change event, so a text that
    # the store cannot encode never leaves the project stale over a write that cannot happen.
    _refuse_unstorable(
        {
            "condition_id": condition_id,
            "source": source,
            "reference": reference,
            "by": actor.by,
            "actor": actor.name,
            "app_version": _app_version(),
        },
        {}
        if approval is None
        else {f"approval {k}": v for k, v in approvals._approval_row(approval).items()},
    )
    _before_write(
        project,
        actor,
        new_version=target is None,
        confirm=confirm,
        note=_request_note(condition_id, target, alpha=alpha, confirm=confirm),
    )

    # A confirmation's rows carry its approval's time, so the two pair (#1788).
    stamp = (
        approval.timestamp
        if approval is not None
        else datetime.now(UTC).isoformat(timespec="microseconds")
    )
    actions = ([_SET] if target is None else []) + ([_CONFIRM] if confirm else [])
    block = np.zeros(len(actions), dtype=FACTORS_DTYPE)
    for i, action in enumerate(actions):
        row = block[i]
        row["condition_id"] = condition_id
        row["version"] = number
        row["action"] = action
        row["alpha"] = alpha
        row["source"] = source
        row["reference"] = reference
        row["by"] = actor.by
        row["actor"] = actor.name
        row["timestamp"] = stamp
        row["app_version"] = _app_version()
    with lock.holding(path, held):
        project._assert_writable()
        with h5py.File(path, "r+") as f:
            project._assert_held_lock(expected_nonce=nonce)
            _append_rows(f, block, None if interrupted is not None else approval)
    factor = leakage_factor(path, condition_id)
    assert factor is not None  # written above
    if confirm:
        _send_confirmation(project, actor, factor)
    return factor


def _append_rows(f: object, block: np.ndarray, approval: Approval | None) -> None:
    """Append the ``alpha.confirm`` approval, then the factor rows, in the open file ``f``.

    HDF5 ``r+`` is not transactional, so the two appends are ordered for recovery, not
    atomicity: the approval goes first and is flushed before the ``confirm`` row is written.
    A process that dies between them leaves at worst an approval with no ``confirm`` row,
    which confirms nothing, and never a confirmed factor with no approval. An error that the
    write raises shrinks both datasets back, so it leaves neither row. When the factor rows
    cannot be shrunk back, the approval stays too, since a ``confirm`` row may stay.
    """
    from tether.project import approvals  # noqa: PLC0415

    settings = f[_SETTINGS]  # type: ignore[index]
    approvals_before = (
        approvals._append_approval(settings, approval) if approval is not None else None
    )
    factor_rows_absent = True
    try:
        if approvals_before is not None:
            f.flush()  # type: ignore[attr-defined]
        if _DATASET not in settings:
            settings.create_dataset(_DATASET, shape=(0,), maxshape=(None,), dtype=FACTORS_DTYPE)
        ds = settings[_DATASET]
        n0 = ds.shape[0]
        factor_rows_absent = False  # from here until the rows are known to be gone again
        ds.resize((n0 + len(block),))
        try:
            ds[n0:] = block
        except BaseException:
            ds.resize((n0,))
            factor_rows_absent = True
            raise
    except BaseException:
        # A confirm row that may still be there keeps its approval.
        if approvals_before is not None and factor_rows_absent:
            approvals._shrink_approvals(settings, approvals_before)
        raise


def _reconfirm_after_rekey(f: object, condition_id: str, *, labeler: str, timestamp: str) -> None:
    """Ask for the factor of a re-key's destination to be confirmed again (#1770).

    A re-key is an evidence change: the molecules of the destination ``condition_id`` are no
    longer the ones its factor was confirmed for. When the latest version of that condition
    is confirmed, this appends one ``set`` row in the open file ``f``: a new version with the
    same value, source and reference, set by the person who re-keyed (``labeler``) at the
    time of the re-key. The factor of the destination then reads as missing until that
    version is confirmed. A destination whose latest version is absent or not confirmed reads
    as missing already and gets no row. The records of the re-key's old id stay as they are,
    and nothing is carried over from them.

    It runs before the re-key writes anything else, and the row is flushed, so a process that
    dies after it leaves at worst a version to confirm, never re-keyed molecules under a
    confirmation that is older than the re-key. Raises ``ValueError``, with nothing written,
    when the version is needed and ``labeler`` is blank or cannot be stored.
    """
    latest: LeakageFactor | None = None
    for version in _versions(_rows(f)):
        if version.condition_id == condition_id and (
            latest is None or version.version > latest.version
        ):
            latest = version
    if latest is None or not latest.confirmed:
        return
    actor = Actor.person(labeler)  # a blank name would make the record unreadable
    _refuse_unstorable({"actor": actor.name, "app_version": _app_version()})
    stamp = datetime.fromisoformat(timestamp).astimezone(UTC).isoformat(timespec="microseconds")
    block = np.zeros(1, dtype=FACTORS_DTYPE)
    row = block[0]
    row["condition_id"] = condition_id
    row["version"] = latest.version + 1
    row["action"] = _SET
    row["alpha"] = latest.alpha
    row["source"] = latest.source
    row["reference"] = latest.reference
    row["by"] = actor.by
    row["actor"] = actor.name
    row["timestamp"] = stamp
    row["app_version"] = _app_version()
    _append_rows(f, block, None)
    f.flush()  # type: ignore[attr-defined]


def _before_rekey(
    path: Path,
    from_condition_id: str,
    to_condition_id: str,
    *,
    is_merge: bool,
    labeler: str,
    locked: bool,
) -> None:
    """Refuse a re-key that the correction state does not take, or send its event first (#1786).

    Every re-key leaves the factor of its destination ``to_condition_id`` missing: a new id
    has no record, a confirmed version is followed by the one that
    [`_reconfirm_after_rekey`][] adds, and an unconfirmed one stays unconfirmed. So the state
    follows it as it follows a factor write that leaves a version unconfirmed
    ([`_before_write`][]): it is refused in CALIBRATION_APPROVED, and in CORRECTED_REVIEW and
    ANALYSIS_READY the evidence-change event goes before the re-key writes, by the person who
    re-keys (``labeler``), so the state is CALIBRATION_STALE. In GAMMA_REVIEW and
    CALIBRATION_BLOCKED the unconfirmed version may wait, since the approval refuses while a
    factor is missing (#1761). In every other state nothing is sent.

    It runs under the transition lock and the writer guard of the re-key, after the re-key's
    own checks and before it writes. The event's note names the re-key requested, so a re-key
    that fails after the event (a full disk) leaves CALIBRATION_STALE, never re-keyed
    molecules under a corrected state. ``locked`` says that the project's writer lock is
    present: a transition needs it, as [`send_event`][tether.project.correction_states.send_event]
    does, so an unlocked project is refused before the event.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project import lock  # noqa: PLC0415

    status, rows = cs._snapshot(path, cs.PROJECT_SCOPE)
    state = status.state
    if state is cs.CorrectionState.CALIBRATION_APPROVED:
        raise cs.CorrectionTransitionError(
            "the bleedthrough factors are frozen in CALIBRATION_APPROVED, and a re-key changes "
            "the evidence of its destination's factor; apply the correction version first, "
            "and a re-key then makes the calibration stale"
        )
    event = {
        cs.CorrectionState.CORRECTED_REVIEW: cs.CorrectionEvent.CALIBRATION_EVIDENCE_CHANGES,
        cs.CorrectionState.ANALYSIS_READY: cs.CorrectionEvent.FACTOR_EVIDENCE_CHANGES,
    }.get(state)
    if event is None:
        return
    if not locked:
        raise lock.LockedError(None, path=lock.lock_path(path))
    actor = Actor.person(labeler)  # a blank name would make the record unreadable
    _refuse_unstorable({"actor": actor.name, "app_version": _app_version()})
    word = "merge" if is_merge else "re-key"
    note = (
        f"requested: {word} of {approval_subject(from_condition_id)} into "
        f"{approval_subject(to_condition_id)}, whose bleedthrough factor is then missing"
    )
    (edge,) = (t for t in cs.TRANSITIONS if t.source is state and t.event is event)
    row = {
        "scope": cs.PROJECT_SCOPE,
        "from_state": state.value,
        "event": event.value,
        "to_state": edge.target.value,
        "by": actor.by,
        "actor": actor.name,
        "detail": json.dumps({"note": note}, sort_keys=True),
        "timestamp": datetime.now(UTC).isoformat(timespec="microseconds"),
        "app_version": _app_version(),
    }
    seen = len(rows)

    def check(f: object) -> None:
        if len([r for r in cs._rows(f) if r["scope"] == cs.PROJECT_SCOPE]) != seen:
            raise cs.CorrectionTransitionError(
                "the correction state of the project changed while the re-key was checked"
            )

    cs._append(path, row, check)


def _refuse_unstorable(*fields: dict[str, str]) -> None:
    """Refuse a text that the store cannot hold, before anything is written.

    h5py stores each text as UTF-8 with no NUL character: a lone surrogate (a code point in
    U+D800 to U+DFFF, which a file name read with ``surrogateescape`` can carry) raises
    ``UnicodeEncodeError`` and a NUL ``ValueError``, both in the middle of the write. Raises
    ``ValueError`` naming the field instead.
    """
    for texts in fields:
        for name, text in texts.items():
            try:
                text.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"the {name} of a bleedthrough factor cannot be stored: {text!r} is not "
                    f"valid text ({exc.reason} at position {exc.start})"
                ) from None
            if "\x00" in text:
                raise ValueError(
                    f"the {name} of a bleedthrough factor cannot be stored: {text!r} holds a "
                    "NUL character"
                )


def _request_note(
    condition_id: str, target: LeakageFactor | None, *, alpha: float, confirm: bool
) -> str:
    """Return the note of an evidence-change event: the change asked for, sent before the write.

    It names the requested change, not a version that the write would store, so a write that
    fails after the event leaves no note that names a version the record does not hold. Only
    a confirmation of a stored version names that version, since the record holds it.
    """
    subject = approval_subject(condition_id)
    if target is not None:
        return (
            f"requested: confirm version {target.version} of the bleedthrough factor of {subject}"
        )
    word = "set and confirm" if confirm else "set"
    return f"requested: {word} a new bleedthrough factor of {subject}, alpha {alpha!r}"


def _before_write(
    project: Project, actor: Actor, *, new_version: bool, confirm: bool, note: str
) -> None:
    """Refuse a write that the correction state does not take, or send its event first."""
    from tether.project import correction_states as cs  # noqa: PLC0415

    state = cs.read_correction_state(project.path).state
    if state is cs.CorrectionState.CALIBRATION_APPROVED:
        raise cs.CorrectionTransitionError(
            "the bleedthrough factors are frozen in CALIBRATION_APPROVED; apply the correction "
            "version first, and a change then makes the calibration stale"
        )
    if (
        new_version
        and not confirm
        and state
        in (
            cs.CorrectionState.GAMMA_REVIEW,
            cs.CorrectionState.CALIBRATION_BLOCKED,
        )
    ):
        raise cs.CorrectionTransitionError(
            f"G03 has no way from {state} back to BLEEDTHROUGH_REQUIRED, so a new bleedthrough "
            "factor cannot wait there unconfirmed; set the new factor and confirm it in one step"
        )
    if state is cs.CorrectionState.CORRECTED_REVIEW:
        cs.send_event(project, cs.CorrectionEvent.CALIBRATION_EVIDENCE_CHANGES, actor, note=note)
    elif state is cs.CorrectionState.ANALYSIS_READY:
        cs.send_event(project, cs.CorrectionEvent.FACTOR_EVIDENCE_CHANGES, actor, note=note)


def _app_version() -> str:
    from tether.io.schema import _app_version as version  # noqa: PLC0415

    return version()
