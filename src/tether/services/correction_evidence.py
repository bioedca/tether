# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The evidence of the three correction review pages, and the report of each (#930).

The correction states BLEEDTHROUGH_REQUIRED, GAMMA_REVIEW and CALIBRATION_BLOCKED of G03 each
have a page in the application where a person sees the evidence and decides (PRD §7.2). This
module holds the part of those pages that is not a widget, so that ``tether correct`` (#656)
can call it too:

* [`bleedthrough_evidence`][] — each condition with the α its leakage pass estimated and the
  latest version of its bleedthrough factor (#926), and whether that factor is missing;
* [`gamma_evidence`][] — the γ evidence table (#927) with the estimate of each condition and
  why the factors cannot be approved yet
  ([`approval_refusal`][tether.services.correction_versions.approval_refusal]);
  [`contributor_trace`][] reads the trace of one contributor and its step window;
* [`blocked_evidence`][] — why the project is blocked, and the two ways out: new evidence, or
  an override that is valid and has a source (#361);
* [`report_dict`][] and [`write_report`][] — the report of each page: a JSON file and a PNG
  image beside it whose name starts with the JSON's stem, so the pair is the evidence that an
  approval records ([`report_files`][tether.project.approvals.report_files]).
  [`report_path`][] names a new report in the folder beside the project.

A report holds no time and no person's name, so the same project gives the same files
whoever writes them, the page or a command (the equality of #930 and #656). An exclusion
says whether a person, a recipe policy or the estimator made it, not who.

A report names its project and its decision (ADR-0179, #1879). ``project_identity`` is a
checksum of the movies of the project, and ``decision`` holds the factors that a decision with
this report as its evidence records, or ``null``. [`given_report_refusal`][] compares both, so
``--report`` takes only a report of the same project, page and factors.

[`set_gamma_contributor_held`][] is the service command behind the include and exclude of
the γ page: [`set_gamma_contributor`][tether.project.gamma_contributors.set_gamma_contributor]
on a [`Project`][tether.project.core.Project] handle that holds the lock, as
[`set_bleedthrough_factor_held`][tether.services.correction_factors.set_bleedthrough_factor_held]
is for a factor. The correction state follows it as that function says (#925).

Like [`tether.services.corrections`][], this is not a registered service command itself:
``tether correct report`` and ``tether correct contributor`` (#656) call it through
[`tether.services.correction_commands`][]. It imports the core only when it runs (ADR-0100).
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections import defaultdict
from datetime import UTC, datetime
from itertools import zip_longest
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.services.base import CommandFailed, RequestRefused

if TYPE_CHECKING:
    from os import PathLike

    import numpy as np

    from tether.project.core import Project
    from tether.project.gamma import GammaSummary
    from tether.project.leakage_factors import LeakageFactor
    from tether.services.corrections import CorrectionFailure

__all__ = [
    "BLEEDTHROUGH",
    "BLOCKED",
    "GAMMA",
    "REPORT_KINDS",
    "BleedthroughEvidence",
    "BlockedEvidence",
    "ConditionFactor",
    "ConditionGammaEstimate",
    "Contributor",
    "ContributorTrace",
    "DecidedFactor",
    "GammaEvidence",
    "bleedthrough_evidence",
    "blocked_evidence",
    "confirm_refusal",
    "contributor_trace",
    "factor_sources",
    "frozen_refusal",
    "gamma_evidence",
    "given_report_refusal",
    "pending_inclusion",
    "report_dict",
    "report_path",
    "set_gamma_contributor_held",
    "stored_confirmation",
    "write_report",
]

#: The kind of each page's report, as [`write_report`][] takes it.
BLEEDTHROUGH = "bleedthrough"
GAMMA = "gamma"
BLOCKED = "blocked"
REPORT_KINDS: tuple[str, ...] = (BLEEDTHROUGH, GAMMA, BLOCKED)

#: The version of the report's JSON layout: 2 names the project and the decision (ADR-0179).
_REPORT_VERSION = 2


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _finite(value: object) -> float | None:
    """Return ``value`` as a float, or ``None`` when it is missing or not finite."""
    if value is None:
        return None
    number = float(value)  # type: ignore[arg-type]
    return number if math.isfinite(number) else None


def _state(path: str | PathLike[str]) -> str:
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415

    return read_correction_state(path).state.value


def _molecule_conditions(path: str | PathLike[str]) -> tuple[list[str], list[str], list[str]]:
    """Return each ``/molecules`` row's key, condition and correction method, in order."""
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        table = f["molecules"][TABLE][()]
    keys = [_text(v) for v in table["molecule_key"]]
    conditions = [_text(v) for v in table["condition_id"]]
    methods = [_text(v) for v in table["correction_method"]]
    return keys, conditions, methods


def _stamped(path: str | PathLike[str], group: str) -> dict[str, dict[str, object]]:
    """Return the per-condition provenance of ``/settings/<group>`` by condition."""
    import h5py  # noqa: PLC0415

    from tether.project._condition_scope import read_conditions  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        entries = read_conditions(f["settings"].get(group)) or []
    return {_text(e.get("condition_id", "")): dict(e) for e in entries}


# --- the bleedthrough page ---------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class ConditionFactor:
    """The bleedthrough factor of one condition, as its page shows it.

    ``estimate`` is the α that the last leakage pass estimated for the condition and
    ``n_qualifying`` the molecules it rests on; both are ``None`` when no pass estimated one
    (withheld, or no pass). ``factor`` is the latest version of the record (#926), or
    ``None`` when the condition has none.
    """

    condition_id: str
    n_molecules: int
    estimate: float | None
    n_qualifying: int | None
    factor: LeakageFactor | None

    @property
    def missing(self) -> bool:
        """Whether the factor is missing: no version, or its latest is not confirmed."""
        return self.factor is None or not self.factor.confirmed


@dataclasses.dataclass(frozen=True)
class BleedthroughEvidence:
    """The bleedthrough page of a project: its correction state and each condition."""

    state: str
    conditions: tuple[ConditionFactor, ...]

    @property
    def missing(self) -> tuple[str, ...]:
        """The conditions whose factor is missing, in ``/molecules`` order."""
        return tuple(c.condition_id for c in self.conditions if c.missing)


def factor_sources() -> tuple[str, ...]:
    """Return the sources a bleedthrough factor can have.

    They are [`SOURCES`][tether.project.leakage_factors.SOURCES], in that order; the source of
    an estimate is ``"estimated"``.
    """
    from tether.project.leakage_factors import SOURCES  # noqa: PLC0415

    return tuple(SOURCES)


def confirm_refusal(alpha: str, source: str, reference: str) -> str | None:
    """Return why a factor typed as text cannot be confirmed, or ``None`` when it can.

    ``alpha`` is the text of the value; the rest is the confirm rule
    ([`confirm_problem`][tether.project.leakage_factors.confirm_problem]).
    """
    from tether.project.leakage_factors import confirm_problem  # noqa: PLC0415

    try:
        value = float(alpha)
    except ValueError:
        return "enter α as a number"
    return confirm_problem(value, source, reference)


def stored_confirmation(
    evidence: BleedthroughEvidence,
    condition_id: str,
    alpha: float | str,
    source: str,
    reference: str,
) -> LeakageFactor | None:
    """Return the latest factor of ``condition_id`` when it is confirmed with these values.

    A confirmation of the same α, source and reference then stores nothing. The reference is
    compared as the store keeps it, with no space at its ends.
    """
    factor = next((c.factor for c in evidence.conditions if c.condition_id == condition_id), None)
    if factor is None or not factor.confirmed:
        return None
    same = (factor.alpha, factor.source, factor.reference) == (
        float(alpha),
        source,
        reference.strip(),
    )
    return factor if same else None


def frozen_refusal(
    evidence: BleedthroughEvidence,
    condition_id: str,
    alpha: float | str,
    source: str,
    reference: str,
) -> str | None:
    """Return why the factor of ``condition_id`` cannot change now, or ``None`` when it can.

    An approval freezes the factors, so in CALIBRATION_APPROVED the store refuses each change
    of one. The values of the confirmed factor change nothing, so they are not refused. This
    is the part of the **Confirm factor** rule that reads the project; [`confirm_refusal`][]
    reads the values, and passes first, so ``alpha`` is a number or its text (#1878).
    """
    if evidence.state != "CALIBRATION_APPROVED":
        return None
    if stored_confirmation(evidence, condition_id, alpha, source, reference) is not None:
        return None
    return (
        "the bleedthrough factors are frozen in CALIBRATION_APPROVED; apply the approved version "
        "first (Apply version, or tether correct apply), and a change then makes the "
        "calibration stale"
    )


def bleedthrough_evidence(path: str | PathLike[str]) -> BleedthroughEvidence:
    """Return the bleedthrough page of the project at ``path`` (a read, no lock)."""
    from tether.project.leakage_factors import current_leakage_factors  # noqa: PLC0415

    _keys, conditions, _methods = _molecule_conditions(path)
    counts: dict[str, int] = {}
    for condition in conditions:
        counts[condition] = counts.get(condition, 0) + 1
    stamped = _stamped(path, "leakage")
    latest = current_leakage_factors(path)
    rows = []
    for condition, n in counts.items():
        entry = stamped.get(condition, {})
        qualifying = entry.get("n_qualifying")
        rows.append(
            ConditionFactor(
                condition_id=condition,
                n_molecules=n,
                estimate=_finite(entry.get("alpha")),
                n_qualifying=None if qualifying is None else int(qualifying),  # type: ignore[call-overload]
                factor=latest.get(condition),
            )
        )
    return BleedthroughEvidence(state=_state(path), conditions=tuple(rows))


# --- the gamma page ----------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Contributor:
    """One row of the γ evidence table (#927), as the γ page shows it.

    ``pre_window`` and ``post_window`` are the absolute frames ``[start, end)`` of the levels
    before and after the acceptor-bleach ``step``. ``decided_by`` is who made an exclusion:
    ``"person"``, ``"policy"`` or ``"estimator"`` (its gates), and ``""`` for an included row.
    ``molecule_row`` is the ``/molecules`` row the γ pass read, or ``-1`` when no row matches:
    two molecules can share a ``molecule_key``, so the row, not the key, names the molecule.
    """

    molecule_key: str
    condition_id: str
    step: int
    pre_window: tuple[int, int]
    post_window: tuple[int, int]
    ratio: float | None
    gamma: float | None
    gate: str
    included: bool
    reason: str
    decided_by: str
    molecule_row: int


def _contributor_rows(path: str | PathLike[str], table: Any) -> list[int]:
    """Return the ``/molecules`` row of each γ evidence row, or ``-1`` where none matches.

    The γ pass writes one evidence row for each molecule it read, in ``/molecules`` order, so
    the evidence rows are a subsequence of the molecules it read. It skips a molecule with an
    empty ``frame_range``, and one whose condition's α was withheld (``alpha`` is NaN), so
    those are skipped here too: the first never, the second unless no other molecule fits,
    since α can change after the pass. Each evidence row then takes the next molecule with
    its ``molecule_key``, preferring the one whose acceptor-bleach frame is the row's
    ``step``. Two molecules that share a key so keep their own rows.
    ``_match_rows`` does the match in one pass over the molecules (#1822).
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        molecules = f["molecules"][TABLE][()]
    return _match_rows(
        keys=[_text(v) for v in molecules["molecule_key"]],
        steps=[int(v[1]) for v in molecules["bleach_frames"]],
        examined=[int(v[1]) > int(v[0]) for v in molecules["frame_range"]],
        with_alpha=[not math.isnan(float(v)) for v in molecules["alpha"]],
        entries=[(_text(entry["molecule_key"]), int(entry["step"])) for entry in table],
    )


class _Queue:
    """Rows in ascending order, read from the front past a floor that only rises."""

    __slots__ = ("front", "rows")

    def __init__(self) -> None:
        self.rows: list[int] = []
        self.front = 0

    def first_from(self, floor: int) -> int:
        """Return the earliest row at or after ``floor``, or ``-1``; drop the rows before it."""
        rows, front = self.rows, self.front
        while front < len(rows) and rows[front] < floor:
            front += 1
        self.front = front
        return rows[front] if front < len(rows) else -1


def _match_rows(
    *,
    keys: list[str],
    steps: list[int],
    examined: list[bool],
    with_alpha: list[bool],
    entries: list[tuple[str, int]],
) -> list[int]:
    """Match each evidence entry ``(key, step)`` to a molecule row, as ``_contributor_rows`` says.

    An entry takes the earliest examined molecule with its key after the last row matched,
    ranked: the step and an α, then the step, then an α, then any. Each rank is a queue of rows
    built in one pass over the molecules, keyed by the molecule key (and the step for the first
    two). The floor of every read only rises, so each queue is read past each of its rows at
    most once and the whole match is linear in the molecules and the entries, where scanning
    the molecules after the floor for each entry was quadratic (#1822).
    """
    by_step_alpha: defaultdict[tuple[str, int], _Queue] = defaultdict(_Queue)
    by_step: defaultdict[tuple[str, int], _Queue] = defaultdict(_Queue)
    by_alpha: defaultdict[str, _Queue] = defaultdict(_Queue)
    by_key: defaultdict[str, _Queue] = defaultdict(_Queue)
    for i, key in enumerate(keys):
        if not examined[i]:
            continue
        by_key[key].rows.append(i)
        by_step[key, steps[i]].rows.append(i)
        if with_alpha[i]:
            by_alpha[key].rows.append(i)
            by_step_alpha[key, steps[i]].rows.append(i)
    rows: list[int] = []
    after = 0
    for key, step in entries:
        row = -1
        ranked = (
            by_step_alpha.get((key, step)),
            by_step.get((key, step)),
            by_alpha.get(key),
            by_key.get(key),
        )
        for queue in ranked:
            if queue is not None and (row := queue.first_from(after)) >= 0:
                break
        rows.append(row)
        if row >= 0:
            after = row + 1
    return rows


@dataclasses.dataclass(frozen=True)
class ConditionGammaEstimate:
    """The γ of one condition in the stored γ pass: ``None`` when withheld."""

    condition_id: str
    gamma: float | None
    n_qualifying: int
    n_excluded: int
    few_clean_steps: bool


@dataclasses.dataclass(frozen=True)
class GammaEvidence:
    """The γ page of a project.

    ``minimum`` is the number of included contributors a condition needs
    (``min_qualifying_traces`` of the stored pass), or ``None`` before a γ pass. ``refusal``
    is why the factors cannot be approved now, or ``None`` when they can.
    """

    state: str
    contributors: tuple[Contributor, ...]
    conditions: tuple[ConditionGammaEstimate, ...]
    minimum: int | None
    refusal: str | None

    @property
    def valid(self) -> bool:
        """Whether the estimate is valid, so that Approve is allowed."""
        return self.refusal is None


def gamma_evidence(path: str | PathLike[str]) -> GammaEvidence:
    """Return the γ page of the project at ``path`` (a read, no lock)."""
    import h5py  # noqa: PLC0415

    from tether.project.gamma_contributors import read_gamma_contributors  # noqa: PLC0415
    from tether.services.correction_versions import approval_refusal  # noqa: PLC0415

    keys, conditions, _methods = _molecule_conditions(path)
    condition_of = dict(zip(keys, conditions, strict=True))
    table = read_gamma_contributors(path)
    contributors = []
    for row, molecule_row in zip(table, _contributor_rows(path, table), strict=True):
        key = _text(row["molecule_key"])
        included = bool(row["included"])
        contributors.append(
            Contributor(
                molecule_key=key,
                condition_id=(
                    conditions[molecule_row] if molecule_row >= 0 else condition_of.get(key, "")
                ),
                step=int(row["step"]),
                pre_window=(int(row["pre_window"][0]), int(row["pre_window"][1])),
                post_window=(int(row["post_window"][0]), int(row["post_window"][1])),
                ratio=_finite(row["ratio"]),
                gamma=_finite(row["gamma"]),
                gate=_text(row["gate"]),
                included=included,
                reason=_text(row["reason"]),
                decided_by="" if included else (_text(row["by"]) or "estimator"),
                molecule_row=molecule_row,
            )
        )
    estimates = tuple(
        ConditionGammaEstimate(
            condition_id=condition,
            gamma=_finite(entry.get("gamma")),
            n_qualifying=int(entry.get("n_qualifying", 0)),  # type: ignore[call-overload]
            n_excluded=int(entry.get("n_excluded", 0)),  # type: ignore[call-overload]
            few_clean_steps=bool(entry.get("few_clean_steps", False)),
        )
        for condition, entry in _stamped(path, "gamma").items()
    )
    with h5py.File(path, "r") as f:
        stamp = f["settings"].get("gamma")
        stamped = None if stamp is None else stamp.attrs.get("min_qualifying_traces")
        minimum = None if stamped is None else int(stamped)
    try:
        refusal = approval_refusal(path)
    except (KeyError, OSError, ValueError) as exc:
        refusal = f"the γ evidence could not be read: {exc}"
    return GammaEvidence(
        state=_state(path),
        contributors=tuple(contributors),
        conditions=estimates,
        minimum=minimum,
        refusal=refusal,
    )


@dataclasses.dataclass(frozen=True)
class ContributorTrace:
    """The trace of one γ contributor: the two intensities the γ pass read, and its windows."""

    molecule_key: str
    layer: str
    donor: np.ndarray
    acceptor: np.ndarray
    step: int
    pre_window: tuple[int, int]
    post_window: tuple[int, int]


def contributor_trace(path: str | PathLike[str], index: int) -> ContributorTrace:
    """Return the trace of the γ contributor at ``index`` (a read, no lock).

    ``index`` is the contributor's position in [`gamma_evidence`][]'s ``contributors``: the
    row of the γ evidence table, which names one molecule even when two share a key. The
    intensities are those of the layer the stored γ pass read (``intensity_quantity``).
    Raises ``KeyError`` when ``index`` is not a row of the γ evidence table, or when its
    molecule is no longer a row of ``/molecules``.
    """
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from tether.project.trace_layers import INTENSITY_QUANTITY_LAYERS  # noqa: PLC0415

    contributors = gamma_evidence(path).contributors
    if not 0 <= index < len(contributors):
        raise KeyError(f"{index!r} is not a row of the γ evidence table")
    row = contributors[index]
    if row.molecule_row < 0:
        raise KeyError(f"{row.molecule_key!r} is not a molecule of the project")
    with h5py.File(path, "r") as f:
        quantity = _text(f["settings"]["gamma"].attrs["intensity_quantity"])
        donor_layer, acceptor_layer = INTENSITY_QUANTITY_LAYERS[quantity]
        donor = np.asarray(f["traces"][donor_layer][row.molecule_row], dtype=np.float64)
        acceptor = np.asarray(f["traces"][acceptor_layer][row.molecule_row], dtype=np.float64)
    return ContributorTrace(
        molecule_key=row.molecule_key,
        layer=quantity,
        donor=donor,
        acceptor=acceptor,
        step=row.step,
        pre_window=row.pre_window,
        post_window=row.post_window,
    )


# --- the blocked view --------------------------------------------------------------------------

#: The two ways out of CALIBRATION_BLOCKED (G03), as the blocked view names them.
_WAYS_OUT = (
    "new evidence: load a donor-only sample, or include γ contributors again",
    "an override that is valid and has a source: a manual α and γ for a condition",
)


@dataclasses.dataclass(frozen=True)
class BlockedEvidence:
    """The blocked view of a project.

    ``failure`` is the total correction failure the project records
    ([`correction_failure`][tether.services.corrections.correction_failure]), or ``None``.
    ``reason`` names the last transition when the state is CALIBRATION_BLOCKED: its event and
    its note. ``ways_out`` are the two ways out of G03.
    """

    state: str
    failure: CorrectionFailure | None
    reason: str
    ways_out: tuple[str, ...] = _WAYS_OUT

    @property
    def blocked(self) -> bool:
        """Whether the view is due: a recorded failure, or the state CALIBRATION_BLOCKED."""
        return self.failure is not None or self.state == "CALIBRATION_BLOCKED"


def blocked_evidence(path: str | PathLike[str]) -> BlockedEvidence:
    """Return the blocked view of the project at ``path`` (a read, no lock)."""
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415
    from tether.services.corrections import correction_failure  # noqa: PLC0415

    status = read_correction_state(path)
    state = status.state.value
    reason = ""
    if state == "CALIBRATION_BLOCKED" and status.last is not None:
        note = _text(status.last.detail.get("note", ""))
        reason = status.last.event.value + (f": {note}" if note else "")
    return BlockedEvidence(state=state, failure=correction_failure(path), reason=reason)


# --- the reports -------------------------------------------------------------------------------


def _factor_dict(factor: LeakageFactor | None) -> dict[str, object] | None:
    if factor is None:
        return None
    return {
        "version": factor.version,
        "alpha": _finite(factor.alpha),
        "source": factor.source,
        "reference": factor.reference,
        "confirmed": factor.confirmed,
        "problem": factor.problem,
    }


def _evidence(path: str | PathLike[str], kind: str) -> object:
    """Return the evidence of the page ``kind``, or refuse an unknown kind."""
    if kind == BLEEDTHROUGH:
        return bleedthrough_evidence(path)
    if kind == GAMMA:
        return gamma_evidence(path)
    if kind == BLOCKED:
        return blocked_evidence(path)
    raise ValueError(f"unknown report {kind!r} (known: {', '.join(REPORT_KINDS)})")


@dataclasses.dataclass(frozen=True)
class DecidedFactor:
    """The bleedthrough factor that a confirmation stores, as its report names it."""

    condition_id: str
    alpha: float | str
    source: str
    reference: str


def _project_identity(path: str | PathLike[str]) -> dict[str, str]:
    """Return the identity of the project: a checksum of its movies, and what it is made of.

    It is the SHA-256 of the ``movie_id`` and the file checksum of each movie, or of the
    ``molecule_id`` and the ``molecule_key`` of each molecule in a project with no movie: the
    rule by which an analysis set knows a project (#934). A copy has the same identity.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.correction_versions import _canonical, _sha256  # noqa: PLC0415

    of, columns = "movies", ["movie_id", "sha256"]
    with h5py.File(path, "r") as f:
        if not f[of][TABLE].shape[0]:
            of, columns = "molecules", ["molecule_id", "molecule_key"]
        table = f[of][TABLE].fields(columns)[()]
    rows = sorted([_text(row[name]) for name in columns] for row in table)
    return {"of": of, "sha256": _sha256(_canonical(rows))}


#: What the report of an approval says of each condition that the version freezes.
_APPROVED_FIELDS = (
    "condition_id",
    "alpha",
    "alpha_source",
    "alpha_manual",
    "gamma",
    "gamma_source",
    "gamma_manual",
)


def _decision(
    path: str | PathLike[str], evidence: object, factor: DecidedFactor | None
) -> dict[str, object] | None:
    """Return the decision that the report of ``evidence`` is made for, or ``None``.

    A bleedthrough report names the ``factor`` that its caller is to confirm. A gamma report
    names the factors that an approval would freeze now, with the SHA-256 that the version
    then holds (``factors_sha256``), and ``None`` while the factors cannot be approved.
    """
    if factor is not None:
        if not isinstance(evidence, BleedthroughEvidence):
            raise ValueError("only a bleedthrough report names a factor to confirm")
        named = {
            "condition_id": factor.condition_id,
            "alpha": float(factor.alpha),
            "source": factor.source,
            "reference": factor.reference.strip(),  # as the store keeps it
        }
        return {"step": "alpha.confirm", "factors": [named]}
    if not isinstance(evidence, GammaEvidence) or not evidence.valid:
        return None
    import h5py  # noqa: PLC0415

    from tether.project import correction_versions as cv  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        frozen, _evidence_rows = cv._freeze(f, cv._applied(f))
    conditions: Any = frozen["conditions"]
    return {
        "step": "gamma.approve",
        "factors": [{name: c[name] for name in _APPROVED_FIELDS} for c in conditions],
        "factors_sha256": cv._sha256(cv._canonical(frozen)),
    }


def _as_dict(
    path: str | PathLike[str], kind: str, evidence: object, factor: DecidedFactor | None
) -> dict[str, object]:
    """Return the JSON of the report of ``evidence``, the page ``kind`` of ``path``."""
    head: dict[str, object] = {
        "report": kind,
        "report_version": _REPORT_VERSION,
        "project": Path(path).name,
        "project_identity": _project_identity(path),
        "decision": _decision(path, evidence, factor),
    }
    if isinstance(evidence, BleedthroughEvidence):
        return {
            **head,
            "state": evidence.state,
            "missing": list(evidence.missing),
            "conditions": [
                {
                    "condition_id": c.condition_id,
                    "n_molecules": c.n_molecules,
                    "estimate": c.estimate,
                    "n_qualifying": c.n_qualifying,
                    "factor": _factor_dict(c.factor),
                }
                for c in evidence.conditions
            ],
        }
    if isinstance(evidence, GammaEvidence):
        return {
            **head,
            "state": evidence.state,
            "valid": evidence.valid,
            "refusal": evidence.refusal,
            "min_qualifying_traces": evidence.minimum,
            "conditions": [dataclasses.asdict(c) for c in evidence.conditions],
            "contributors": [
                {
                    **dataclasses.asdict(c),
                    "pre_window": list(c.pre_window),
                    "post_window": list(c.post_window),
                }
                for c in evidence.contributors
            ],
        }
    assert isinstance(evidence, BlockedEvidence)
    failure = evidence.failure
    return {
        **head,
        "state": evidence.state,
        "blocked": evidence.blocked,
        "reason": evidence.reason,
        "failed_conditions": [] if failure is None else list(failure.conditions),
        "every_molecule": False if failure is None else failure.every_molecule,
        "ways_out": list(evidence.ways_out),
        "methods": _method_counts(path),
    }


def report_dict(
    path: str | PathLike[str], kind: str, *, factor: DecidedFactor | None = None
) -> dict[str, object]:
    """Return the report of the page ``kind`` (one of [`REPORT_KINDS`][]) for ``path``.

    It is what [`write_report`][] writes as JSON. ``factor`` is the factor that a bleedthrough
    report is the evidence of. Raises ``ValueError`` for an unknown kind, and for a ``factor``
    with another page.
    """
    return _as_dict(path, kind, _evidence(path, kind), factor)


def given_report_refusal(
    path: str | PathLike[str],
    kind: str,
    report: str | PathLike[str],
    *,
    factor: DecidedFactor | None = None,
) -> str | None:
    """Return why the file ``report`` is not the evidence of the decision, else ``None``.

    The decision is the confirmation of ``factor`` for the bleedthrough page, and the approval
    of the factors as they are now for the gamma page. The report must have this version of the
    layout and name the same project, page and factors, compared exactly (ADR-0179). The name
    of the project file is not compared, so a project that was renamed keeps its reports.
    """
    try:
        given = json.loads(Path(report).read_text(encoding="utf-8"))
    except (OSError, RecursionError, ValueError) as exc:
        return f"it cannot be read as JSON: {exc}"
    if not isinstance(given, dict) or "report_version" not in given:
        return "it is not a report of a correction page"
    if given["report_version"] != _REPORT_VERSION:
        return (
            f"it has report version {given['report_version']!r}, and a decision needs version "
            f"{_REPORT_VERSION}, which names the project and the factors; write it again"
        )
    decided = report_dict(path, kind, factor=factor)
    if given.get("report") != kind:
        return f"it is the report of the page {given.get('report')!r}, not {kind!r}"
    if given.get("project_identity") != decided["project_identity"]:
        named = given.get("project")
        return f"it is of another project ({named!r}), or of other movies of this one"
    if given.get("decision") is None:
        return "it names no factors of a decision"
    if given["decision"] != decided["decision"]:
        return f"its factors are not those of the decision: {_difference(given, decided)}"
    return None


def _difference(given: dict[str, Any], decided: dict[str, Any]) -> str:
    """Return the first condition whose factors differ between two reports, as text."""
    named = given["decision"].get("factors") if isinstance(given["decision"], dict) else None
    theirs = named if isinstance(named, list) else []
    ours = [] if decided["decision"] is None else decided["decision"]["factors"]
    for mine, other in zip_longest(ours, theirs):
        if mine != other:
            pair = (json.dumps(v, ensure_ascii=False) for v in (other, mine))
            return "the report has {}, and the decision {}".format(*pair)
    return "a molecule has another factor or method now, or a movie another trace generation"


def _method_counts(path: str | PathLike[str]) -> dict[str, dict[str, int]]:
    """Return the number of molecules of each correction method, by condition."""
    _keys, conditions, methods = _molecule_conditions(path)
    counts: dict[str, dict[str, int]] = {}
    for condition, method in zip(conditions, methods, strict=True):
        per = counts.setdefault(condition, {})
        per[method] = per.get(method, 0) + 1
    return counts


def _label(condition_id: str) -> str:
    return condition_id or "(no condition)"


def _nan(value: float | None) -> float:
    return math.nan if value is None else value


def _draw_bleedthrough(axes: object, evidence: BleedthroughEvidence) -> None:
    from tether.fret.leakage import LEAKAGE_CEILING  # noqa: PLC0415

    x = list(range(len(evidence.conditions)))
    estimate = [_nan(c.estimate) for c in evidence.conditions]
    factor = [_nan(None if c.factor is None else c.factor.alpha) for c in evidence.conditions]
    axes.bar([i - 0.2 for i in x], estimate, width=0.4, label="estimated α")  # type: ignore[attr-defined]
    axes.bar([i + 0.2 for i in x], factor, width=0.4, label="factor α, latest version")  # type: ignore[attr-defined]
    axes.axhline(LEAKAGE_CEILING, color="0.4", lw=0.8, ls="--", label="ceiling")  # type: ignore[attr-defined]
    axes.set_xticks(x, [_label(c.condition_id) for c in evidence.conditions])  # type: ignore[attr-defined]
    axes.set_ylabel("leakage factor α")  # type: ignore[attr-defined]
    axes.set_title(f"Bleedthrough: state {evidence.state}", fontsize=9)  # type: ignore[attr-defined]
    axes.legend(fontsize=7, frameon=False)  # type: ignore[attr-defined]


def _draw_gamma(axes: object, evidence: GammaEvidence) -> None:
    order = [c.condition_id for c in evidence.conditions]
    order += [c.condition_id for c in evidence.contributors if c.condition_id not in order]
    order = list(dict.fromkeys(order))
    for i, condition in enumerate(order):
        rows = [c for c in evidence.contributors if c.condition_id == condition]
        for included, style in ((True, {"color": "C0"}), (False, {"color": "C3", "mfc": "none"})):
            values = [c.gamma for c in rows if c.included is included and c.gamma is not None]
            label = ("included" if included else "excluded") if i == 0 else None
            axes.plot([i] * len(values), values, "o", ms=4, label=label, **style)  # type: ignore[attr-defined]
    for estimate in evidence.conditions:
        if estimate.gamma is not None:
            i = order.index(estimate.condition_id)
            axes.hlines(estimate.gamma, i - 0.3, i + 0.3, color="k", lw=1.2)  # type: ignore[attr-defined]
    axes.set_xticks(list(range(len(order))), [_label(c) for c in order])  # type: ignore[attr-defined]
    axes.set_xlim(-0.6, max(len(order) - 0.4, 0.6))  # type: ignore[attr-defined]
    axes.set_ylabel("trace γ; bar: the condition's γ")  # type: ignore[attr-defined]
    verdict = "valid" if evidence.valid else "not valid"
    axes.set_title(f"Gamma: state {evidence.state}, estimate {verdict}", fontsize=9)  # type: ignore[attr-defined]
    if evidence.contributors:
        axes.legend(fontsize=7, frameon=False)  # type: ignore[attr-defined]


def _draw_blocked(
    axes: object, evidence: BlockedEvidence, methods: dict[str, dict[str, int]]
) -> None:
    names = list(methods)
    kinds = sorted({m for per in methods.values() for m in per})
    bottom = [0] * len(names)
    for method in kinds:
        heights = [methods[n].get(method, 0) for n in names]
        axes.bar([_label(n) for n in names], heights, bottom=bottom, label=method or "(none)")  # type: ignore[attr-defined]
        bottom = [b + h for b, h in zip(bottom, heights, strict=True)]
    axes.set_ylabel("molecules, by correction method")  # type: ignore[attr-defined]
    axes.set_title(f"Blocked view: state {evidence.state}", fontsize=9)  # type: ignore[attr-defined]
    if kinds:
        axes.legend(fontsize=7, frameon=False)  # type: ignore[attr-defined]


def _draw(report: dict[str, object], evidence: object, png: Path) -> None:
    """Draw the figure of ``evidence`` into ``png`` (no pyplot, so no GUI backend)."""
    from matplotlib.figure import Figure  # noqa: PLC0415

    figure = Figure(figsize=(6.0, 3.6), dpi=100)
    axes = figure.add_subplot()
    if isinstance(evidence, BleedthroughEvidence):
        _draw_bleedthrough(axes, evidence)
    elif isinstance(evidence, GammaEvidence):
        _draw_gamma(axes, evidence)
    else:
        assert isinstance(evidence, BlockedEvidence)
        _draw_blocked(axes, evidence, report["methods"])  # type: ignore[arg-type]
    figure.tight_layout()
    figure.savefig(png, format="png", metadata={"Software": None})


def write_report(
    path: str | PathLike[str],
    kind: str,
    json_path: str | PathLike[str],
    *,
    factor: DecidedFactor | None = None,
) -> list[Path]:
    """Write the report of the page ``kind`` for ``path``: the JSON and its PNG beside it.

    The PNG is ``<stem>.png`` beside ``json_path``. Returns the two paths written. The files
    are the same whoever calls this with the same project, so the page and ``tether
    correct`` write equal reports. A caller that is to confirm a bleedthrough factor gives it
    as ``factor``, so the report names it ([`report_dict`][]). Raises ``ValueError`` for an
    unknown kind.
    """
    from tether.services.plots import matplotlib_defaults  # noqa: PLC0415

    evidence = _evidence(path, kind)
    report = _as_dict(path, kind, evidence, factor)
    target = Path(json_path)
    png = target.with_suffix(".png")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    with matplotlib_defaults():  # no matplotlibrc file changes the PNG (#2701)
        _draw(report, evidence, png)
    return [target, png]


def report_path(project: str | PathLike[str], kind: str, *, when: datetime | None = None) -> Path:
    """Return the path of a new report of ``kind`` in the folder beside the project.

    The folder is ``<project stem>-reports`` next to the project file, and the name holds the
    UTC time, so an approval's evidence is never written over by a later report.
    """
    if kind not in REPORT_KINDS:
        raise ValueError(f"unknown report {kind!r} (known: {', '.join(REPORT_KINDS)})")
    stamp = (when or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    location = Path(project)
    return location.parent / f"{location.stem}-reports" / f"{kind}-{stamp}.json"


# --- the service command of the γ page ---------------------------------------------------------


def pending_inclusion(path: str | PathLike[str], molecule_key: str) -> bool:
    """Return whether a stored inclusion of ``molecule_key`` still waits for its event (#1878).

    An inclusion that makes γ valid again stores its γ pass and then sends *new evidence*. If
    the send fails, the project stays in CALIBRATION_BLOCKED with a valid γ, and a repeated
    inclusion sends the event. That is the case when the latest decision of the key is an
    inclusion, no transition is newer than it, and the stored γ pass withholds no γ. A read
    with no lock.
    """
    from tether.project.correction_states import read_correction_state  # noqa: PLC0415
    from tether.project.gamma_contributors import (  # noqa: PLC0415
        _stored_withheld,
        read_gamma_contributor_decisions,
    )

    status = read_correction_state(path)
    if status.state.value != "CALIBRATION_BLOCKED" or status.last is None:
        return False
    rows = read_gamma_contributor_decisions(path)
    decisions = [row for row in rows if _text(row["molecule_key"]) == molecule_key]
    if not decisions or not bool(decisions[-1]["included"]):
        return False
    # Both times are the UTC ISO 8601 text of one fixed width, so they compare as text.
    if _text(decisions[-1]["timestamp"]) <= status.last.timestamp:
        return False
    return not _stored_withheld(Path(path))


def set_gamma_contributor_held(
    project: Project,
    molecule_key: str,
    *,
    include: bool,
    reason: str = "",
    by: str | None = None,
) -> GammaSummary | None:
    """Exclude a γ contributor with a reason, or include it again, on a held ``project``.

    It is [`set_gamma_contributor`][tether.project.gamma_contributors.set_gamma_contributor]
    by the person ``by`` (``None`` reads it as the ``labeler`` of a curation label is), on a
    handle that holds the project's lock; it neither takes nor releases the lock. It returns
    the new γ pass, or ``None`` when the decision changes nothing.

    Raises [`RequestRefused`][tether.services.base.RequestRefused], and writes nothing, when
    an exclusion has no reason, ``molecule_key`` is not a row of the γ evidence table, or the
    state is CALIBRATION_APPROVED, where the evidence is frozen. Raises
    [`CommandFailed`][tether.services.base.CommandFailed] when the handle does not hold the
    lock or the store refuses the write.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project.gamma_contributors import set_gamma_contributor  # noqa: PLC0415
    from tether.project.lock import LockError  # noqa: PLC0415

    text = reason.strip()
    if not include and not text:
        raise RequestRefused("an exclusion of a γ contributor needs a reason")
    keys = {c.molecule_key for c in gamma_evidence(project.path).contributors}
    if molecule_key not in keys:
        raise RequestRefused(f"{molecule_key!r} is not a row of the γ evidence table")
    if _state(project.path) == "CALIBRATION_APPROVED":
        raise RequestRefused(
            "the γ contributor evidence is frozen in CALIBRATION_APPROVED; apply the "
            "correction version first"
        )
    try:
        return set_gamma_contributor(
            project, molecule_key, include=include, actor=cs.Actor.person(by), reason=text
        )
    except (cs.CorrectionTransitionError, KeyError, LockError, OSError, ValueError) as exc:
        raise CommandFailed(str(exc.args[0]) if exc.args else str(exc)) from exc
