# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Frozen correction versions: an approval freezes the factors and their evidence (#929).

G03 has CALIBRATION_APPROVED, "the factors and the contributor evidence are frozen", and its
way out, *apply correction version* (PRD §7.2). "Historical results retain their original
inputs" (G02 note 04). This module keeps each approval as a version that does not change:

* [`approve_correction_version`][] freezes, in one write, what the corrected E of the project
  is made from: for each molecule with frames its applied ``alpha`` and ``gamma`` and the
  correction method they give, for each condition its bleedthrough factor record (#926, the
  latest version, which must be confirmed) and its γ with the source, the active trace generation of
  each movie, and the γ evidence table with the contributor decisions (#927). The version is
  one row of ``/settings/correction_versions``, and the same write sends *approve* with the
  version as its ``factor_version`` (#925). Each approval makes a new version: 1, 2, …
  It is refused while a condition of the molecules has no confirmed bleedthrough factor
  (#1761), and while a molecule with frames does not carry exactly the α of its condition's
  confirmed record (#1795).
* [`apply_correction_version`][] applies the approved version: in one write it gives each
  frozen molecule its frozen factors and method, stamps ``/settings/correction`` with the
  ``correction_version`` (and the per-condition record of the pass), and sends *apply
  correction version* with the version. Corrected E is then made from the version, and the
  stamp names it. A later correction pass writes its own stamp, which names no version.
* [`keep_condition_apparent`][] keeps the molecules of one condition in apparent E by choice, as
  ``otherwise: apparent`` of a recipe policy asks (ADR-0102 §3, #2658). It makes no version.
* [`version_efficiency`][] calculates the corrected E of a molecule from a version again, from
  the frozen factors and the stored traces, so a result of an older version can be made again
  with equal numbers after the evidence changed. The active trace generation of the molecule's
  movie must be the frozen one: a new generation is other data.

**What is applied.** The factors a version freezes are the ones the molecules carry at the
approval: the applied ``/molecules.alpha`` and ``/molecules.gamma`` that the leakage, γ and
correction passes wrote (ADR-0029). The α that γ was measured with is the ``alpha`` of each
row of the frozen γ evidence; an α override run after the γ pass changes the applied α and
not that one. The method of a
molecule is ``corrected`` with a finite α and a γ above 0, ``manual`` where the molecule still
carries a manual factor that ``/settings/correction`` records (#361, #624), and ``apparent-E
(corrections unavailable)`` otherwise. That is the rule
[`compute_corrected_fret`][tether.project.correct.compute_corrected_fret] applies to a
condition it does not override; a pass with no override at all would stamp the manual molecules
``corrected``. The apparent-E toggle of a pass is not frozen: a version is the corrected E of
the project. The latest factor record of each condition is frozen beside the factors and
does not replace them. The approval is refused while a molecule with
frames carries an α other than the confirmed record's, compared exactly (#1795), so the
record's source is the source of the α each frozen molecule carries.

**Never changed, never deleted.** ``/settings/correction_versions`` is a lazily created,
append-only compound dataset under the frozen ``/settings`` container, as
``/settings/approvals`` is (ADR-0126), so ``SCHEMA_VERSION`` does not change and a project
without it has no version. No function writes a row twice or removes one. Each row holds the
SHA-256 of its factors and of its evidence (the identity of the ``factor_version`` record of
ADR-0103), and a read checks both. Each write needs the single-writer lock retained by the
[`Project`][tether.project.core.Project] handle and publishes one staged copy of the project,
so the version, its transition and any approval row are stored together or not at all; a
read takes no lock.

**No names in the frozen documents.** The person who approved is the row's ``by`` and
``actor``, which an anonymized export aliases as it does every such column. The frozen JSON
names no person: who set, confirmed or decided each entry stays in the append-only table that
recorded it (``/settings/leakage_factors``, ``/settings/gamma_contributor_decisions``).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from tether.project.correction_states import Actor

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from tether.project.core import Project
    from tether.project.leakage_factors import LeakageFactor

__all__ = [
    "VERSIONS_DTYPE",
    "AppliedVersion",
    "CorrectionVersion",
    "FrozenMolecule",
    "applied_correction_version",
    "apply_correction_version",
    "approve_correction_version",
    "approved_correction_version",
    "keep_condition_apparent",
    "read_correction_versions",
    "read_correction_version",
    "version_efficiency",
]

_SETTINGS = "settings"
_MOLECULES = "molecules"
_DATASET = "correction_versions"
#: The ``/settings/correction`` attribute that names the version a pass applied.
STAMP_ATTR = "correction_version"


def _str() -> object:
    import h5py  # noqa: PLC0415

    return h5py.string_dtype(encoding="utf-8")


#: ``/settings/correction_versions``: one row for each approval.
VERSIONS_DTYPE = np.dtype(
    [
        ("version", "<i4"),
        ("scope", _str()),
        ("factors", _str()),
        ("factors_sha256", _str()),
        ("evidence", _str()),
        ("evidence_sha256", _str()),
        ("by", _str()),
        ("actor", _str()),
        ("timestamp", _str()),
        ("app_version", _str()),
    ]
)


@dataclass(frozen=True)
class FrozenMolecule:
    """The factors a version applies to one molecule, and the method they give."""

    molecule_key: str
    condition_id: str
    movie_id: str
    alpha: float | None
    gamma: float | None
    method: str


@dataclass(frozen=True)
class CorrectionVersion:
    """One frozen correction version, as [`read_correction_versions`][] returns it.

    ``molecules`` maps each ``molecule_id`` to its [`FrozenMolecule`][]. ``conditions`` holds
    one object for each condition, in ``/molecules`` order: the per-condition record of a
    correction pass (``alpha``, ``alpha_source``, ``gamma``, ``gamma_source`` and the manual
    values) and ``alpha_record``, the condition's bleedthrough factor record (#926) or
    ``None``. ``trace_generations`` maps each ``movie_id`` to its active ``generation_id``.
    ``evidence`` holds the rows of the γ evidence table and ``decisions`` the contributor
    decisions, both as stored at the approval.
    """

    version: int
    scope: str
    molecules: Mapping[str, FrozenMolecule]
    conditions: tuple[Mapping[str, object], ...]
    trace_generations: Mapping[str, str]
    evidence: tuple[Mapping[str, object], ...]
    decisions: tuple[Mapping[str, object], ...]
    factors_sha256: str
    evidence_sha256: str
    approved_by: Actor
    approved_at: str
    app_version: str


@dataclass(frozen=True)
class AppliedVersion:
    """The outcome of [`apply_correction_version`][]: the version and the molecule counts.

    ``n_corrected``, ``n_manual`` and ``n_apparent`` count the molecules with frames by the
    method they took. ``n_not_frozen`` counts those that the version does not hold (added
    after the approval): they take ``apparent-E (corrections unavailable)``, since no approval
    covers them, and so are also counted in ``n_apparent``.
    """

    version: int
    n_corrected: int
    n_manual: int
    n_apparent: int
    n_not_frozen: int


# --- reads ------------------------------------------------------------------------------------


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _number(value: object) -> float | None:
    """Return ``value`` as a finite float, or ``None`` (JSON has no NaN)."""
    if value is None:
        return None
    number = float(value)  # type: ignore[arg-type]
    return number if math.isfinite(number) else None


def _canonical(document: object) -> str:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _rows(f: object) -> np.ndarray:
    settings = f.get(_SETTINGS)  # type: ignore[attr-defined]
    if settings is None or _DATASET not in settings:
        return np.zeros(0, dtype=VERSIONS_DTYPE)
    return settings[_DATASET][()]


def _version(row: np.void) -> CorrectionVersion:
    number = int(row["version"])
    factors, evidence = _text(row["factors"]), _text(row["evidence"])
    for name, text in (("factors", factors), ("evidence", evidence)):
        if _sha256(text) != _text(row[f"{name}_sha256"]):
            raise ValueError(
                f"the {name} of correction version {number} do not match their SHA-256: "
                "the frozen version was changed"
            )
    frozen, proof = json.loads(factors), json.loads(evidence)
    molecules = {
        key: FrozenMolecule(
            molecule_key=m["molecule_key"],
            condition_id=m["condition_id"],
            movie_id=m["movie_id"],
            alpha=m["alpha"],
            gamma=m["gamma"],
            method=m["method"],
        )
        for key, m in frozen["molecules"].items()
    }
    return CorrectionVersion(
        version=number,
        scope=_text(row["scope"]),
        molecules=molecules,
        conditions=tuple(frozen["conditions"]),
        trace_generations=dict(frozen["trace_generations"]),
        evidence=tuple(proof["contributors"]),
        decisions=tuple(proof["decisions"]),
        factors_sha256=_text(row["factors_sha256"]),
        evidence_sha256=_text(row["evidence_sha256"]),
        approved_by=Actor(_text(row["by"]), _text(row["actor"])),
        approved_at=_text(row["timestamp"]),
        app_version=_text(row["app_version"]),
    )


def read_correction_versions(path: str | Path) -> list[CorrectionVersion]:
    """Return every correction version of the project at ``path``, oldest first (a read).

    A project with no ``/settings/correction_versions`` has none. Raises ``ValueError`` when
    a version's factors or evidence do not match their stored SHA-256.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        rows = _rows(f)
    return [_version(r) for r in rows]


def _row_of(f: object, version: int) -> np.void | None:
    """Return the row of ``version`` in the open file, or ``None``, reading only that row."""
    settings = f.get(_SETTINGS)  # type: ignore[attr-defined]
    if settings is None or _DATASET not in settings:
        return None
    ds = settings[_DATASET]
    for i, number in enumerate(ds.fields("version")[()]):
        if int(number) == int(version):
            return ds[i]
    return None


def _version_in(f: object, version: int) -> CorrectionVersion:
    """Return correction version ``version`` read from the open file (as the path reader)."""
    row = _row_of(f, version)
    if row is None:
        raise KeyError(f"the project has no correction version {version}")
    return _version(row)


def read_correction_version(path: str | Path, version: int) -> CorrectionVersion:
    """Return correction version ``version``; raise ``KeyError`` when there is none (a read).

    Only that version's SHA-256 values are checked (``ValueError``), so a changed row of
    another version does not stop this one being read or applied.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        return _version_in(f, version)


def approved_correction_version(path: str | Path) -> int | None:
    """Return the version the last *approve* of the project froze, or ``None`` (a read)."""
    from tether.project import correction_states as cs  # noqa: PLC0415

    approvals = [
        t
        for t in cs.read_correction_transitions(path, cs.PROJECT_SCOPE)
        if t.event is cs.CorrectionEvent.APPROVE
    ]
    if not approvals:
        return None
    return _version_number(approvals[-1].detail.get("factor_version"))


def applied_correction_version(path: str | Path) -> int | None:
    """Return the version that made the corrected E of the project, or ``None`` (a read).

    It is the ``correction_version`` that ``/settings/correction`` names: the stamp of
    [`apply_correction_version`][]. A correction pass run since writes a stamp with no version,
    and then no version is applied. Nor is one once the molecules no longer carry it, since a
    γ or leakage pass or a new trace generation rewrites ``/molecules`` and leaves the stamp:
    a movie the version froze has another active trace generation, a molecule it froze
    carries other factors or another method, or a molecule with frames it does not hold is
    not on apparent E. A store with no row for a movie the version froze (a subset export)
    cannot tell a molecule added since from one of a later generation, so there a molecule
    with frames of that movie that the version does not hold un-names it too. The stamp, the
    version and the molecules are read in one open of the file.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        return _applied_in(f)


def _stamp(f: object) -> int | None:
    """Return the ``correction_version`` that ``/settings/correction`` names, or ``None``."""
    settings = f.get(_SETTINGS)  # type: ignore[attr-defined]
    stamp = None if settings is None else settings.get("correction")
    value = None if stamp is None else stamp.attrs.get(STAMP_ATTR)
    return None if value is None else int(value)


def _applied_in(f: object) -> int | None:
    """Return ``applied_correction_version`` read from the open file."""
    from tether.io.generations import generations_in  # noqa: PLC0415
    from tether.io.schema import TABLE  # noqa: PLC0415

    value = _stamp(f)
    if value is None:
        return None
    row = _row_of(f, value)
    if row is None:
        return None
    frozen = _version(row)
    table = f[_MOLECULES][TABLE][()]  # type: ignore[index]
    active = {g.movie_id: g.generation_id for g in generations_in(f) if g.active}
    for movie, generation in frozen.trace_generations.items():
        if active.get(movie, generation) != generation:  # a movie-less store keeps none
            return None
    unconfirmed = {m for m in frozen.trace_generations if m not in active}
    return value if _carries(table, frozen, unconfirmed) else None


def _carries(table: np.ndarray, frozen: CorrectionVersion, unconfirmed: set[str]) -> bool:
    """Return whether the molecules of ``table`` carry ``frozen``.

    Each molecule the version froze carries its frozen factors and method, and each molecule
    with frames that it does not hold is on apparent E and of no movie in ``unconfirmed``
    (the frozen movies whose generation the store cannot confirm).
    """
    for i, molecule_id in enumerate(table["molecule_id"]):
        molecule = frozen.molecules.get(_text(molecule_id))
        method = _text(table["correction_method"][i])
        if molecule is None:
            first, last = (int(v) for v in table["frame_range"][i])
            movie = _text(table["movie_id"][i])
            if last > first and (movie in unconfirmed or not _apparent(method)):
                return False
        elif (
            _number(table["alpha"][i]) != molecule.alpha
            or _number(table["gamma"][i]) != molecule.gamma
            or method != molecule.method
        ):
            return False
    return True


def _versions_and_applied(path: str | Path) -> tuple[list[tuple[int, Actor, str]], int | None]:
    """Return each version's number, approver and time, and the applied version (a read).

    One open of the file reads both, so a writer that approves and applies in between
    cannot make the applied version one the list lacks (#1791). The list reads only the
    plain columns of each row and checks no SHA-256, so a changed row of a superseded
    version leaves it readable; the applied version is checked as
    ``applied_correction_version`` checks it.
    """
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        settings = f.get(_SETTINGS)
        listing: list[tuple[int, Actor, str]] = []
        if settings is not None and _DATASET in settings:
            plain = settings[_DATASET].fields(["version", "by", "actor", "timestamp"])[()]
            listing = [
                (int(r["version"]), Actor(_text(r["by"]), _text(r["actor"])), _text(r["timestamp"]))
                for r in plain
            ]
        return listing, _applied_in(f)


def _version_number(value: object) -> int | None:
    try:
        return int(str(value))
    except ValueError:
        return None


def _apparent(method: str) -> bool:
    from tether.project.correct import (  # noqa: PLC0415
        METHOD_APPARENT_TOGGLE,
        METHOD_APPARENT_UNAVAILABLE,
    )

    return method in ("", METHOD_APPARENT_TOGGLE, METHOD_APPARENT_UNAVAILABLE)


def version_efficiency(
    path: str | Path,
    version: int,
    molecule_id: str,
    *,
    quantity: str = "corrected",
) -> np.ndarray:
    """Return the per-frame corrected E of ``molecule_id`` made from ``version`` (a read).

    The E is [`corrected_fret`][tether.fret.corrected_fret] of the molecule's stored donor and
    acceptor ``quantity`` layer (``"corrected"`` or ``"raw"``) over its frames, with the frozen
    α and γ of the version; a molecule the version froze in apparent E gets
    [`apparent_fret`][tether.fret.apparent_fret]. A result of an older version is thus made
    again with equal numbers, whatever the factors are now.

    Raises ``KeyError`` when the version, or the molecule in it or in the project, does not
    exist, and ``ValueError`` when the active trace generation of the molecule's movie is not
    the one the version froze: its traces are other data. A store with no row for the movie
    (a subset export, an analysis-only import) holds no generation to compare, and its
    traces cannot be extracted again, so they are read as they are. The version, the
    generation and the traces are read in one open of the file, so a re-extraction that
    publishes meanwhile is either all read or not read at all (#1791).
    """
    import h5py  # noqa: PLC0415

    from tether.fret import apparent_fret, corrected_fret  # noqa: PLC0415
    from tether.io.generations import generations_in  # noqa: PLC0415
    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project.trace_layers import INTENSITY_QUANTITY_LAYERS  # noqa: PLC0415

    donor_layer, acceptor_layer = INTENSITY_QUANTITY_LAYERS[quantity]
    with h5py.File(path, "r") as f:
        frozen = _version_in(f, version)
        if molecule_id not in frozen.molecules:
            raise KeyError(f"correction version {version} holds no molecule {molecule_id!r}")
        molecule = frozen.molecules[molecule_id]
        held = frozen.trace_generations.get(molecule.movie_id)
        try:
            generation = next(
                g.generation_id for g in generations_in(f, molecule.movie_id) if g.active
            )
        except KeyError:  # a movie-less store (a subset export, an analysis-only import)
            generation = held
        if held is not None and generation != held:
            raise ValueError(
                f"the traces of the movie {molecule.movie_id!r} are a later generation than "
                f"the one correction version {version} froze; they are other data"
            )
        table = f[_MOLECULES][TABLE]
        ids = [_text(k) for k in table["molecule_id"]]
        if molecule_id not in ids:
            raise KeyError(f"the project holds no molecule {molecule_id!r}")
        row = ids.index(molecule_id)
        first, last = (int(v) for v in table["frame_range"][row])
        donor = f["traces"][donor_layer][row, first:last]
        acceptor = f["traces"][acceptor_layer][row, first:last]
    if _apparent(molecule.method):
        return apparent_fret(donor, acceptor)
    return corrected_fret(donor, acceptor, alpha=molecule.alpha, gamma=molecule.gamma)  # type: ignore[arg-type]


# --- the freeze -------------------------------------------------------------------------------


def _json_row(row: np.void) -> dict[str, object]:
    """Return one row of a compound dataset as JSON values (a non-finite float is ``None``)."""
    out: dict[str, object] = {}
    for name in row.dtype.names or ():
        value = row[name]
        kind = row.dtype[name].kind
        if kind in ("O", "S", "U"):
            out[name] = _text(value)
        elif kind == "b":
            out[name] = bool(value)
        elif kind in ("i", "u"):
            out[name] = np.asarray(value).tolist()
        else:
            out[name] = [_number(v) for v in np.ravel(value)] if np.ndim(value) else _number(value)
    return out


def _unnamed(doc: dict[str, object], by: str, name: str) -> dict[str, object]:
    """Return ``doc`` with the name in ``name`` dropped when ``by`` says it is a person's.

    A frozen document names no person, since an anonymized export (``curator_alias``)
    aliases the plain ``by``/``actor`` columns and not the keys of a JSON document. Who made
    each decision, set or confirmed each record stays in its own append-only table; a
    policy's text is kept.
    """
    if doc.get(by) == "person":
        doc[name] = None
    return doc


def _record(factor: object | None) -> dict[str, object] | None:
    """Return a bleedthrough factor record (#926) as JSON values with no name, or ``None``."""
    if factor is None:
        return None
    doc = dataclasses.asdict(factor)  # type: ignore[call-overload]
    doc["alpha"] = _number(doc["alpha"])
    for actor in ("set_by", "confirmed_by"):
        if isinstance(doc[actor], dict):
            _unnamed(doc[actor], "by", "name")
    return doc


@dataclass(frozen=True)
class _Applied:
    """The factors the molecules of an open file carry, as a version would freeze them.

    ``table`` is ``/molecules``, ``conditions`` the condition of each of its rows,
    ``methods`` the method of each molecule with frames (by row, in order), and
    ``per_condition`` the per-condition record of a correction pass, with its γ.
    """

    table: np.ndarray
    conditions: list[str]
    methods: dict[int, str]
    per_condition: list[object]


def _applied(f: object) -> _Applied:
    """Return the factors the molecules of the open file carry, with their methods.

    The method of each molecule follows the rule of the module docstring, which keeps a held
    manual factor. The approval preview reads the γ guard from it, and the approval freezes
    it (``_freeze``), so the two read the same γ.
    """
    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project import correct  # noqa: PLC0415
    from tether.project._condition_scope import condition_ids, group_by_condition  # noqa: PLC0415

    table = f[_MOLECULES][TABLE][()]  # type: ignore[index]
    ids = condition_ids(table)
    examined = [i for i, (a, b) in enumerate(table["frame_range"]) if int(b) > int(a)]
    groups = group_by_condition(ids, examined)
    previous = correct._previous_conditions(f)
    held = {c: correct._held_manual(table, rows, previous.get(c)) for c, rows in groups.items()}
    counts = {c: [0, 0, 0] for c in groups}  # corrected, manual, apparent
    methods: dict[int, str] = {}
    for i in examined:
        cond = ids[i]
        alpha, gamma = _number(table["alpha"][i]), _number(table["gamma"][i])
        if alpha is None or gamma is None or gamma <= 0.0:
            method, slot = correct.METHOD_APPARENT_UNAVAILABLE, 2
        elif _text(table["correction_method"][i]) == correct.METHOD_MANUAL and (
            correct._carries_held(table, i, held[cond])
        ):
            method, slot = correct.METHOD_MANUAL, 1
        else:
            method, slot = correct.METHOD_CORRECTED, 0
        counts[cond][slot] += 1
        methods[i] = method
    per_condition = correct._condition_corrections(
        f, table, held, groups, counts, applied=None, alpha_override=None, gamma_override=None
    )
    return _Applied(table, ids, methods, per_condition)


def _gamma_inputs(
    applied: _Applied,
) -> tuple[list[dict[str, object]], list[tuple[str, float | None]]]:
    """Return what the γ guard reads: each condition's γ, and each molecule's with frames."""
    conditions = [
        {
            "condition_id": c.condition_id,  # type: ignore[attr-defined]
            "gamma": c.gamma,  # type: ignore[attr-defined]
            "gamma_manual": list(c.gamma_manual),  # type: ignore[attr-defined]
        }
        for c in applied.per_condition
    ]
    carried = [(applied.conditions[i], _number(applied.table["gamma"][i])) for i in applied.methods]
    return conditions, carried


def _freeze(f: object, applied: _Applied) -> tuple[dict[str, object], dict[str, object]]:
    """Return the factors and the evidence documents of a version, read from the open file.

    The factors are each molecule with frames (by ``molecule_id``) with the factors and the
    method of ``applied``, each condition and the active generation of each movie; the
    evidence is the γ evidence table and the contributor decisions. Neither document names
    a person (see ``_unnamed``).
    """
    from tether.io.generations import generations_in  # noqa: PLC0415
    from tether.project import gamma_contributors as gc  # noqa: PLC0415

    table = applied.table
    molecules: dict[str, dict[str, object]] = {}
    for i, method in applied.methods.items():
        molecules[_text(table["molecule_id"][i])] = {
            "molecule_key": _text(table["molecule_key"][i]),
            "condition_id": applied.conditions[i],
            "movie_id": _text(table["movie_id"][i]),
            "alpha": _number(table["alpha"][i]),
            "gamma": _number(table["gamma"][i]),
            "method": method,
        }
    per_condition = applied.per_condition
    latest = _latest_records(f)
    conditions = []
    for c in per_condition:
        doc = dataclasses.asdict(c)
        for name in ("alpha_manual", "gamma_manual"):
            doc[name] = list(doc[name])
        doc["alpha_record"] = _record(latest.get(c.condition_id))
        conditions.append(doc)
    generations = {g.movie_id: g.generation_id for g in generations_in(f) if g.active}
    factors = {"molecules": molecules, "conditions": conditions, "trace_generations": generations}
    evidence = {
        name: [_unnamed(_json_row(r), "by", "actor") for r in gc._read(f, dataset, dtype)]
        for name, dataset, dtype in (
            ("contributors", gc._CONTRIBUTORS, gc.CONTRIBUTORS_DTYPE),
            ("decisions", gc._DECISIONS, gc.DECISIONS_DTYPE),
        )
    }
    return factors, evidence


def _guard_alpha(f: object) -> str | None:
    """Return why a missing bleedthrough factor refuses the approval, or ``None`` (#1761).

    PRD §7.2: "A missing α or an unapproved γ blocks corrected review and corrected
    analysis". A factor is missing while a condition of the molecules has no confirmed latest
    version of its record (``missing_leakage_factors``).
    The guard of *approve* reads γ alone (ADR-0131 §2), and a project that opens in
    GAMMA_REVIEW (ADR-0131 §6) or left BLEEDTHROUGH_REQUIRED by a *confirm bleedthrough
    factor* that another caller sent can hold a missing factor, so the approval checks the
    record itself before it sends the event, as a factor write checks the state before its
    own write.
    """
    from tether.project.leakage_factors import _missing_in, approval_subject  # noqa: PLC0415

    missing = _missing_in(f)
    if not missing:
        return None
    names = ", ".join(approval_subject(c) for c in missing)
    return (
        f"each condition needs a confirmed bleedthrough factor (missing or not confirmed: {names})"
    )


def _latest_records(f: object) -> dict[str, LeakageFactor]:
    """Return the latest bleedthrough factor record (#926) of each condition that has one."""
    from tether.project import leakage_factors as lf  # noqa: PLC0415

    latest: dict[str, LeakageFactor] = {}
    for factor in lf._versions(lf._rows(f)):
        if (
            factor.condition_id not in latest
            or factor.version > latest[factor.condition_id].version
        ):
            latest[factor.condition_id] = factor
    return latest


def _guard_record_alpha(f: object, applied: _Applied) -> str | None:
    """Return why a confirmed record's α that a molecule does not carry refuses, or ``None``.

    A version applies the α each molecule carries and freezes the latest record of its
    condition beside it, so a confirmed record could cite a source for an α that no molecule
    carries (#1795). Each molecule with frames, the ones a version freezes, must carry exactly
    the α of its condition's confirmed latest record: the maintainer chose exact equality and
    no tolerance (desk card decide-1795-alpha), and a molecule with no α carries another one.
    A condition can hold several α through manual overrides, so the comparison is molecule by
    molecule. A condition whose record is missing or not confirmed is ``_guard_alpha``'s. The
    text names both ways out: the record's α as a manual α override and then the γ pass again
    (γ is measured on α-corrected intensities), or a confirmed record of the applied α.
    """
    from tether.project.leakage_factors import approval_subject  # noqa: PLC0415

    latest = _latest_records(f)
    off: dict[str, list[float | None]] = {}
    for i in applied.methods:
        cond = applied.conditions[i]
        record = latest.get(cond)
        if record is None or not record.confirmed:
            continue
        carried = _number(applied.table["alpha"][i])
        if carried != record.alpha:
            off.setdefault(cond, []).append(carried)
    if not off:
        return None
    named = "; ".join(
        f"{approval_subject(cond)}: its record version {latest[cond].version} has "
        f"α {latest[cond].alpha!r}, and {len(values)} of its molecules with frames "
        f"{'carries' if len(values) == 1 else 'carry'} another α ({_alpha_values(values)})"
        for cond, values in off.items()
    )
    return (
        "each molecule needs the α of its condition's confirmed bleedthrough factor "
        f"({named}): apply the record's α as a manual α override and run the γ pass again, "
        "or set and confirm a record with the applied α"
    )


def _alpha_values(values: list[float | None], most: int = 3) -> str:
    """Return the distinct α of ``values``, the first ``most`` of them, as text."""
    distinct = sorted({v for v in values if v is not None})
    shown = [repr(v) for v in distinct] + (["none"] if None in values else [])
    return ", ".join(shown[:most]) + (", …" if len(shown) > most else "")


def _guard_gamma(
    conditions: list[Mapping[str, object]], carried: Iterable[tuple[str, float | None]]
) -> tuple[float | None, str]:
    """Return the γ that the *approve* guard reads, and the note that names each γ.

    The guard holds when every condition has a finite γ above 0 and each of its molecules
    with frames carries one; it reads the γ of the first condition then, and ``None``
    otherwise (as the bleedthrough guard of #926 reads the first condition's α). A condition
    whose movies carry different manual γ (#624) has no one γ: it holds when each of them is
    finite and above 0. A γ pass that applies a condition's γ gives each of its molecules
    with frames a γ above 0, so a molecule with none came after the pass (a re-extraction,
    an import): the γ was not measured on it, and the guard waits for a γ pass. ``carried``
    holds the condition and the γ of each molecule with frames (``_gamma_inputs``).
    """
    from tether.project.leakage_factors import approval_subject  # noqa: PLC0415

    if not conditions:
        return None, "the project has no molecule with frames, so no γ"
    without: dict[str, int] = {}
    for cond, gamma in carried:
        if gamma is None or gamma <= 0.0:
            without[cond] = without.get(cond, 0) + 1
    values: list[tuple[float | None, ...]] = []
    for c in conditions:
        one = _number(c["gamma"])  # type: ignore[arg-type]
        several = tuple(_number(v) for v in c.get("gamma_manual") or ())  # type: ignore[union-attr]
        values.append(several if one is None and several else (one,))
    named = ", ".join(
        f"{approval_subject(str(c['condition_id']))} {'/'.join(repr(x) for x in v)}"
        + _carry_none(without.get(str(c["condition_id"]), 0), v)
        for c, v in zip(conditions, values, strict=True)
    )
    if any(without.values()) or any(x is None or x <= 0.0 for v in values for x in v):
        return None, f"γ of each condition: {named}"
    return values[0][0], f"γ of each condition: {named}"


def _carry_none(n: int, values: tuple[float | None, ...]) -> str:
    """Return the note on the molecules of a condition with a γ that carry none, or ``""``."""
    if not n or any(x is None or x <= 0.0 for x in values):
        return ""
    return f" ({n} of its molecules carry no γ: run the γ pass again)"


# --- writes -----------------------------------------------------------------------------------


def _epoch_guard(project: Project, write_guard: Callable[[], None] | None) -> Callable[[], None]:
    """Return a guard that holds while the writer lock held now stays this writer's."""
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project import lock  # noqa: PLC0415

    epoch = cs._held_nonce(project)

    def guard() -> None:
        if cs._held_nonce(project) != epoch:
            raise lock.LockedError(lock.read_lock(project.path), path=project.lock_path)
        if write_guard is not None:
            write_guard()

    return guard


def _append_version(settings: object, row: Mapping[str, object]) -> None:
    """Append one row to ``correction_versions`` in the open ``/settings``, created on first use."""
    block = np.zeros(1, dtype=VERSIONS_DTYPE)
    for name in VERSIONS_DTYPE.names or ():
        block[name][0] = row[name]
    if _DATASET not in settings:  # type: ignore[operator]
        settings.create_dataset(  # type: ignore[attr-defined]
            _DATASET, shape=(0,), maxshape=(None,), dtype=VERSIONS_DTYPE
        )
    ds = settings[_DATASET]  # type: ignore[index]
    n0 = ds.shape[0]
    ds.resize((n0 + 1,))
    try:
        ds[n0:] = block
    except BaseException:
        ds.resize((n0,))
        raise


def _record_inputs(
    path: Path,
    node: str,
    instance: str,
    inputs: dict[tuple[str, str], str],
    guard: Callable[[], None],
) -> None:
    """Record the ADR-0103 inputs of a version once, in the staged copy at ``path``.

    A version records the active trace generation of each movie under the movie's id, the
    identity a re-extraction compares and marks through (edges 7 and 8), and a correction
    version also the factor version it applies (edge 19). With them, the next version made
    from the same movies supersedes the stale marks of the one it replaces in
    [`tether.project.readiness`][], so ``tether status`` stops naming it.
    """
    from tether.project import jobs  # noqa: PLC0415

    if not inputs or any(
        r.node == node and r.instance == instance for r in jobs.read_recorded_inputs(path)
    ):
        return
    jobs.record_inputs_in(path, node, instance, inputs, write_guard=guard)


def _next_number(f: object) -> int:
    """Return the number of the next version: above every stored one and every approval's.

    An *approve* sent by hand (``send_event``) names a ``factor_version`` and stores no
    version row, and a re-extraction marks that number stale while it is in force. A frozen
    version that took the same number would match those marks at *finish review*, so the
    next number is above both the stored rows and each numeric ``factor_version`` of an
    *approve* transition (#1791). A project with neither starts at 1.
    """
    from tether.project import correction_states as cs  # noqa: PLC0415

    numbers = [int(v) for v in _rows(f)["version"]]
    for row in cs._rows(f):
        if row["event"] == cs.CorrectionEvent.APPROVE.value and row["detail"]:
            number = _version_number(json.loads(row["detail"]).get("factor_version"))
            if number is not None:
                numbers.append(number)
    return max(numbers, default=0) + 1


def approve_correction_version(
    project: Project,
    actor: Actor,
    *,
    report: str | Path | None = None,
    note: str = "",
    write_guard: Callable[[], None] | None = None,
) -> CorrectionVersion:
    """Approve the factors of the project as a new correction version, and return it.

    In GAMMA_REVIEW this freezes the factors and their evidence (module docstring) as the
    next version and sends *approve*, by ``actor``, with the version as its
    ``factor_version`` and the γ of the first condition (the guard holds only when every
    condition has a finite γ above 0 that each of its molecules with frames carries). Before
    the event, each condition of the molecules must have a confirmed bleedthrough factor
    record (#926): the guard of *approve* does not read the record, so this does (#1761).
    Each molecule with frames must carry exactly the α of that record (#1795). With
    ``report``, one ``gamma.approve`` approval of
    each condition records the evidence (ADR-0102 §4), as ``tether approve`` would. The
    version, its transition and the approvals are published in one staged copy of the
    project, or not at all. Sent again right after it succeeded, it changes nothing and
    returns the version the approval froze.

    ``project`` holds the single-writer lock: the publish is bound to its nonce and to the
    caller's ``write_guard``, and the project's transitions in this process wait meanwhile.

    Raises
    ------
    tether.project.correction_states.CorrectionTransitionError
        Outside GAMMA_REVIEW, before anything is written.
    tether.project.correction_states.CorrectionGuardError
        When a condition of the molecules has no confirmed bleedthrough factor (the message
        names each one), when a condition has no finite γ above 0, when a molecule with
        frames of it carries none, or when a molecule with frames carries an α other than
        its condition's confirmed record (the message names both ways out): nothing is
        published.
    ValueError
        When ``report`` is given and is not readable, before anything is written.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock, or the lock changes hands before the
        publish.
    """
    from tether.project import approvals  # noqa: PLC0415
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415
    from tether.project.leakage_factors import approval_subject  # noqa: PLC0415

    if report is not None:
        approvals.report_files(report)  # refuse an unreadable report before any write
    with cs._transition_lock(project.path):
        status = cs.read_correction_state(project.path)
        if status.state is not cs.CorrectionState.GAMMA_REVIEW:
            if status.last is not None and status.last.event is cs.CorrectionEvent.APPROVE:
                frozen = approved_correction_version(project.path)
                if frozen is not None:
                    try:
                        return read_correction_version(project.path, frozen)
                    except KeyError:  # an approval sent by hand froze no version here
                        pass
            raise cs.CorrectionTransitionError(
                f"the event {cs.CorrectionEvent.APPROVE.value!r} is not possible in the "
                f"state {status.state}"
            )
        guard = _epoch_guard(project, write_guard)
        with guarded_project_write(project.path, write_guard=guard, label="approve") as staged:
            import h5py  # noqa: PLC0415

            with h5py.File(staged, "r") as f:
                missing = _guard_alpha(f)
                applied = _applied(f)
                off = _guard_record_alpha(f, applied)
                factors, evidence = _freeze(f, applied)
                number = _next_number(f)
            if missing is not None:
                raise cs.CorrectionGuardError(missing)
            gamma, named = _guard_gamma(*_gamma_inputs(applied))
            if off is not None and gamma is not None:  # a γ refusal goes first, as *approve*'s
                raise cs.CorrectionGuardError(off)
            text = f"correction version {number} frozen; {named}"
            try:
                cs.send_event(
                    project,
                    cs.CorrectionEvent.APPROVE,
                    actor,
                    gamma=gamma,
                    factor_version=str(number),
                    note=f"{text}; {note}" if note.strip() else text,
                    into=staged,
                )
            except cs.CorrectionGuardError as exc:
                raise cs.CorrectionGuardError(f"{exc} ({named})") from exc
            factors_text, evidence_text = _canonical(factors), _canonical(evidence)
            row = {
                "version": number,
                "scope": cs.PROJECT_SCOPE,
                "factors": factors_text,
                "factors_sha256": _sha256(factors_text),
                "evidence": evidence_text,
                "evidence_sha256": _sha256(evidence_text),
                "by": actor.by,
                "actor": actor.name,
                "timestamp": datetime.now(UTC).isoformat(timespec="microseconds"),
                "app_version": _app_version(),
            }
            subjects = [approval_subject(str(c["condition_id"])) for c in factors["conditions"]]  # type: ignore[union-attr]
            records = [
                approvals._new_approval(
                    step="gamma.approve",
                    subject=subject,
                    by=actor.by,
                    actor=actor.name,
                    report=report,
                )
                for subject in (subjects if report is not None else [])
            ]
            with h5py.File(staged, "r+") as f:
                guard()
                _append_version(f[_SETTINGS], row)
                for record in records:
                    approvals._append_approval(f[_SETTINGS], record)
            generations = factors["trace_generations"]
            inputs = {("trace_generation", m): str(g) for m, g in generations.items()}  # type: ignore[union-attr]
            _record_inputs(staged, "factor_version", str(number), inputs, guard)
    return read_correction_version(project.path, number)


def _counts(table: np.ndarray, frozen: CorrectionVersion) -> AppliedVersion:
    """Return the molecules with frames of ``table`` counted by method and by the version."""
    from tether.project.correct import METHOD_MANUAL  # noqa: PLC0415

    corrected = manual = apparent = not_frozen = 0
    for i, (a, b) in enumerate(table["frame_range"]):
        if int(b) <= int(a):
            continue
        not_frozen += _text(table["molecule_id"][i]) not in frozen.molecules
        method = _text(table["correction_method"][i])
        if _apparent(method):
            apparent += 1
        elif method == METHOD_MANUAL:
            manual += 1
        else:
            corrected += 1
    return AppliedVersion(frozen.version, corrected, manual, apparent, not_frozen)


def _apply(f: object, frozen: CorrectionVersion) -> None:
    """Give the molecules of the open file the factors of ``frozen``, and stamp the pass."""
    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project import correct  # noqa: PLC0415
    from tether.project._condition_scope import condition_ids, group_by_condition  # noqa: PLC0415

    table = f[_MOLECULES][TABLE][:]  # type: ignore[index]
    ids = condition_ids(table)
    examined = [i for i, (a, b) in enumerate(table["frame_range"]) if int(b) > int(a)]
    groups = group_by_condition(ids, examined)
    counts = {c: [0, 0, 0] for c in groups}  # corrected, manual, apparent
    for i in examined:
        molecule = frozen.molecules.get(_text(table["molecule_id"][i]))
        if molecule is None:  # no approval covers a molecule added since
            method = correct.METHOD_APPARENT_UNAVAILABLE
        else:
            table["alpha"][i] = math.nan if molecule.alpha is None else molecule.alpha
            table["gamma"][i] = math.nan if molecule.gamma is None else molecule.gamma
            method = molecule.method
        slot = correct._COUNT_SLOT[method]
        counts[ids[i]][slot] += 1
        table["correction_method"][i] = method
        table["correction_confidence"][i] = 0.0 if slot == 2 else 1.0
    f[_MOLECULES][TABLE][:] = table  # type: ignore[index]
    recorded = {str(c["condition_id"]): c for c in frozen.conditions}
    entries = []
    for cond, (n_corrected, n_manual, n_apparent) in counts.items():
        doc = recorded.get(cond, {})
        entries.append(
            correct.ConditionCorrection(
                condition_id=cond,
                alpha=doc.get("alpha"),  # type: ignore[arg-type]
                gamma=doc.get("gamma"),  # type: ignore[arg-type]
                alpha_source=doc.get("alpha_source"),  # type: ignore[arg-type]
                gamma_source=doc.get("gamma_source"),  # type: ignore[arg-type]
                n_molecules=n_corrected + n_manual + n_apparent,
                n_corrected=n_corrected,
                n_manual=n_manual,
                n_apparent=n_apparent,
                total_failure=(n_corrected + n_manual) == 0,
                alpha_manual=tuple(doc.get("alpha_manual", ())),  # type: ignore[arg-type]
                gamma_manual=tuple(doc.get("gamma_manual", ())),  # type: ignore[arg-type]
            )
        )
    totals = [sum(c[k] for c in counts.values()) for k in range(3)]
    correct._stamp_correction_settings(
        f,
        apparent_e_only=False,
        alpha_override=None,
        gamma_override=None,
        n_molecules=sum(totals),
        n_corrected=totals[0],
        n_manual=totals[1],
        n_apparent=totals[2],
        total_failure=(totals[0] + totals[1]) == 0,
        conditions=entries,
        order=list(dict.fromkeys(ids)),
    )
    f[_SETTINGS]["correction"].attrs[STAMP_ATTR] = int(frozen.version)  # type: ignore[index]


def keep_condition_apparent(
    project: Project, condition_id: str, *, write_guard: Callable[[], None] | None = None
) -> int:
    """Keep the molecules of ``condition_id`` in apparent E by choice; return how many changed.

    Each molecule with frames of the condition takes the method ``apparent-E (user toggle)``,
    the one that a correction pass with ``apparent_e_only`` gives the whole project, and keeps
    the α and γ it carries. ``/settings/correction`` is stamped again, with the record of each
    other condition as it was. No approval and no transition is stored, and no molecule of
    another condition changes. A condition that is there already is left as it is. A later
    correction pass over the project ends the choice, as it ends the choice for the project.

    ``project`` holds the single-writer lock, to which the publish is bound. Raises
    ``ValueError``, with nothing written, while a molecule of the condition carries a manual α
    or γ: the record of where the value comes from would be lost, and a later pass would take
    the value for an estimate. ``correct run`` is refused there for the same reason.
    """
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project import correct  # noqa: PLC0415
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project._condition_scope import condition_ids  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415

    choice = correct.METHOD_APPARENT_TOGGLE
    with cs._transition_lock(project.path):
        guard = _epoch_guard(project, write_guard)
        with h5py.File(project.path, "r") as f:
            table = f[_MOLECULES][TABLE][()]
        ids = condition_ids(table)
        framed = [i for i, (a, b) in enumerate(table["frame_range"]) if int(b) > int(a)]
        rows = [i for i in framed if ids[i] == condition_id]
        changed = [i for i in rows if _text(table["correction_method"][i]) != choice]
        if not changed:
            return 0
        n_manual = sum(
            _text(table["correction_method"][i]) == correct.METHOD_MANUAL for i in changed
        )
        if n_manual:
            raise ValueError(
                f"{n_manual} molecule(s) of {condition_id!r} carry a manual α or γ, and apparent "
                "E by choice would lose the record of where it comes from"
            )
        for i in changed:
            table["correction_method"][i] = choice
            table["correction_confidence"][i] = 0.0
        totals = [0, 0, 0]  # corrected, manual, apparent
        for i in framed:
            slot = correct._COUNT_SLOT.get(_text(table["correction_method"][i]))
            if slot is not None:  # a molecule that no pass stamped counts in no method
                totals[slot] += 1
        with (
            guarded_project_write(project.path, write_guard=guard, label="apparent") as staged,
            h5py.File(staged, "r+") as f,
        ):
            f[_MOLECULES][TABLE][:] = table
            version = _stamp(f)
            previous = correct._previous_conditions(f)
            correct._stamp_correction_settings(
                f,
                apparent_e_only=all(_text(table["correction_method"][i]) == choice for i in framed),
                alpha_override=None,
                gamma_override=None,
                n_molecules=len(framed),
                n_corrected=totals[0],
                n_manual=totals[1],
                n_apparent=totals[2],
                total_failure=(totals[0] + totals[1]) == 0,
                conditions=correct._condition_corrections(
                    f,
                    table,
                    {condition_id: {}},
                    {condition_id: rows},
                    {condition_id: [0, 0, len(rows)]},
                    applied=None,
                    alpha_override=None,
                    gamma_override=None,
                ),
                carried={c: e for c, e in previous.items() if c != condition_id},
                order=list(dict.fromkeys(ids)),
            )
            if version is not None:  # the version stays applied while its molecules carry it
                f[_SETTINGS]["correction"].attrs[STAMP_ATTR] = version
    return len(changed)


def apply_correction_version(
    project: Project,
    actor: Actor,
    *,
    version: int | None = None,
    note: str = "",
    write_guard: Callable[[], None] | None = None,
) -> AppliedVersion:
    """Apply the approved correction version to the project, and return the counts.

    In CALIBRATION_APPROVED this gives each molecule the version froze its frozen ``alpha``,
    ``gamma`` and method, writes ``/settings/correction`` with the version as its
    ``correction_version`` (module docstring), and sends *apply correction version*, by
    ``actor``, with the version. A molecule with frames that the version does not hold takes
    ``apparent-E (corrections unavailable)``. The molecules, the stamp and the transition are
    published in one staged copy of the project, or not at all. Sent again right after it
    succeeded, it changes nothing and returns the counts of the molecules as they are, while
    ``/settings/correction`` still names the version and the molecules still carry it (a
    new trace generation is not checked, since a stale version may be applied); once a pass
    has rewritten either, the retry is refused.

    Only the version that the last approval froze is applied: ``version``, when given, must be
    that one, so a caller that read an older approval is refused rather than given a newer
    version. Applying does not read the stale marks of ADR-0103: a version whose evidence went
    stale after the approval (a re-extraction) is still applied, and *finish review* refuses
    it (#925). An approval then makes a new version, which supersedes those marks.

    Raises
    ------
    tether.project.correction_states.CorrectionTransitionError
        Outside CALIBRATION_APPROVED, before anything is written; also for a retry once the
        version is no longer applied.
    ValueError
        When ``version`` is not the approved version, or the approval froze no version
        stored here: nothing is written.
    tether.project.lock.LockedError
        If ``project`` does not hold the writer lock, or the lock changes hands before the
        publish.
    """
    import h5py  # noqa: PLC0415

    from tether.io.generations import generations_in  # noqa: PLC0415
    from tether.io.schema import TABLE  # noqa: PLC0415
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415

    event = cs.CorrectionEvent.APPLY_CORRECTION
    with cs._transition_lock(project.path):
        status = cs.read_correction_state(project.path)
        approved = approved_correction_version(project.path)
        if status.state is not cs.CorrectionState.CALIBRATION_APPROVED:
            last = status.last
            applied = (
                None if last is None else _version_number(last.detail.get("correction_version"))
            )
            refused = f"the event {event.value!r} is not possible in the state {status.state}"
            if (
                last is not None
                and last.event is event
                and applied is not None
                and version in (None, applied)
            ):
                with h5py.File(project.path, "r") as f:
                    row = _row_of(f, applied)
                    frozen = None if row is None else _version(row)
                    table = f[_MOLECULES][TABLE][()]
                    stamped = _stamp(f)
                if frozen is not None and stamped == applied and _carries(table, frozen, set()):
                    return _counts(table, frozen)
                if frozen is not None:
                    refused += (
                        f": correction version {applied} is no longer applied, since a pass "
                        "after it rewrote the factors of the molecules or the stamp"
                    )
            raise cs.CorrectionTransitionError(refused)
        if approved is None:
            raise ValueError("the approval froze no correction version, so none can be applied")
        if version is not None and int(version) != approved:
            raise ValueError(
                f"correction version {version} is not the approved one, {approved}: only the "
                "version that the last approval froze is applied"
            )
        try:
            frozen = read_correction_version(project.path, approved)
        except KeyError as exc:
            raise ValueError(
                f"the approval froze correction version {approved}, and the project does not "
                "hold it"
            ) from exc
        guard = _epoch_guard(project, write_guard)
        text = f"correction version {approved} applied"
        with guarded_project_write(project.path, write_guard=guard, label="apply") as staged:
            with h5py.File(staged, "r+") as f:
                guard()
                _apply(f, frozen)
                table = f[_MOLECULES][TABLE][()]
                inputs = {("factor_version", str(approved)): frozen.factors_sha256}
                inputs |= {
                    ("trace_generation", g.movie_id): g.generation_id
                    for g in generations_in(f)
                    if g.active
                }
            _record_inputs(staged, "correction_version", str(approved), inputs, guard)
            cs.send_event(
                project,
                event,
                actor,
                correction_version=str(approved),
                note=f"{text}; {note}" if note.strip() else text,
                into=staged,
            )
    return _counts(table, frozen)


def _app_version() -> str:
    from tether.io.schema import _app_version as version  # noqa: PLC0415

    return version()
