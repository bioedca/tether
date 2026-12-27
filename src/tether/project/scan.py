# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The candidates of a model scan: what a fit takes, and how a candidate is stored (ADR-0181).

A model scan fits a frozen version of an analysis set (ADR-0178) with several families and
state counts. This module holds the project side of it:

* [`scan_version`][] gives the version a scan can use, and [`scan_parts`][] divides it into
  what one fit takes: the whole version, or one condition;
* [`read_fit_input`][] reads the traces of exactly the frozen ``molecule_id`` values, from
  each project of the version;
* [`write_scan_candidate`][] stores a fit as ``/settings/scan_candidates/<name>``. It never
  replaces anything;
* [`read_scan_candidates`][], [`read_scan_model`][] and [`stale_reasons`][] read them back, and
  [`require_current_candidate`][] refuses a stale one. The active fit is chosen through it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from tether.idealize.scan import StateTable, score_of
from tether.project.analysis_sets import (
    OWNER,
    AnalysisSetOutdated,
    AnalysisSetVersion,
    FrozenMolecule,
    read_analysis_set_versions,
    read_project_links,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.idealize.driver import IdealizationResult
    from tether.project.core import Project
    from tether.project.idealize import StoredIdealization

__all__ = [
    "CandidateStale",
    "FitInput",
    "ScanCandidate",
    "ScanFitFacts",
    "ScanPart",
    "candidate_name",
    "free_name",
    "group_of_condition",
    "read_fit_input",
    "read_scan_candidates",
    "read_scan_model",
    "readable_name",
    "require_current_candidate",
    "scan_parts",
    "scan_version",
    "stale_reasons",
    "write_scan_candidate",
]

_SETTINGS = "settings"
_CANDIDATES = "scan_candidates"
_NODE = "fit"
_VERSION_NODE = "analysis_set_version"
#: The trace layer a scan fits, the one ``tether idealize`` fits by default.
_QUANTITY = "corrected"
#: The label of a fit of the whole version, and the first part of its name.
_ALL = "all"


class CandidateStale(ValueError):  # noqa: N818 - named for what the caller sees
    """A stale candidate was asked for as the active fit."""


@dataclass(frozen=True)
class ScanPart:
    """What one fit of a scan takes: the whole version, or one condition of it."""

    label: str
    molecules: tuple[FrozenMolecule, ...]
    #: The condition group, or ``""``.
    group: str = ""
    #: The project reference and the condition of a condition in no group, or ``""``.
    project: str = ""
    condition_id: str = ""

    @property
    def scope(self) -> str:
        """``version`` or ``condition``."""
        return "condition" if self.group or self.condition_id else "version"

    @property
    def key(self) -> str:
        """The text that names this part in its version; ``""`` for the whole version."""
        if self.scope == "version":
            return ""
        return f"group:{self.group}" if self.group else f"{self.project}:{self.condition_id}"

    def answers_to(self, text: str) -> bool:
        """Whether a user who writes ``text`` can mean this condition."""
        return text in {self.key, self.group or self.condition_id, self.label}


@dataclass(frozen=True)
class FitInput:
    """The traces of one fit, one row for each molecule of its [`ScanPart`][]."""

    #: Donor and acceptor, ``(n_molecules, n_frames, 2)``; zeros after the end of a trace.
    raw: np.ndarray
    windows: np.ndarray
    hashes: tuple[str, ...]


@dataclass(frozen=True)
class ScanFitFacts:
    """What a scan knows about one fit beside its model."""

    scan_id: str
    job_id: str
    family: str
    nstates: int
    seed: int
    settings: Mapping[str, float | int | bool]
    #: The iterations tMAVEN stores, or ``None`` for a family with none.
    iterations: int | None
    seconds: float
    states: StateTable


@dataclass(frozen=True)
class ScanCandidate:
    """A stored candidate, without its paths ([`read_scan_model`][] gives the model)."""

    name: str
    set_id: str
    version: int
    version_identity: str
    #: The condition, as in [`ScanPart`][]. ``molecules`` there is not read back.
    part: ScanPart
    facts: ScanFitFacts
    model_type: str
    nstates_fit: int
    score: float | None
    score_type: str
    #: For each molecule of the fit: its project reference, ``molecule_id`` and input hash.
    molecules: tuple[tuple[str, str, str], ...]
    created_utc: str
    app_version: str

    @property
    def instance(self) -> str:
        """The instance id of the candidate in the dependency graph (ADR-0103)."""
        return _instance(self.name)


def _instance(name: str) -> str:
    return f"{_CANDIDATES}/{name}"


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


# --- what a scan fits ---------------------------------------------------------------------------


def scan_version(
    path: str | Path, set_id: str, version: int | None = None, *, check_data: bool = True
) -> AnalysisSetVersion:
    """Return the latest version of the set ``set_id`` when a scan can use it (a read).

    Raises ``ValueError`` when the set has no version or ``version`` is not its latest one,
    and [`AnalysisSetOutdated`][tether.project.analysis_sets.AnalysisSetOutdated] when the data
    of a project changed after the freeze. ``check_data=False`` leaves that last check out: a
    selection needs only the data of its own candidate, which [`stale_reasons`][] checks.
    """
    versions = read_analysis_set_versions(path, set_id)
    if not versions:
        raise ValueError("the analysis set has no frozen version; freeze it first")
    latest = versions[-1]
    if version is not None and version != latest.version:
        raise ValueError(
            f"version {version} is not the latest version of the analysis set "
            f"{latest.definition.name!r}: scan version {latest.version}"
        )
    changes = latest.changes() if check_data else ()
    if changes:
        label = f"version {latest.version} of the analysis set {latest.definition.name!r}"
        raise AnalysisSetOutdated(label, changes)
    return latest


def _paths(version: AnalysisSetVersion) -> dict[str, Path]:
    links = read_project_links(version.owner_path)
    return {r: version.owner_path if r == OWNER else links[r].path for r in version.projects}


def scan_parts(version: AnalysisSetVersion, *, each_condition: bool) -> tuple[ScanPart, ...]:
    """Divide ``version`` into what each fit takes, in the order of its molecules.

    The whole version is one part. With ``each_condition``, each condition group is one, and
    each condition in no group is one for each project (ADR-0178). The movies of a part stay
    together, also in a per-movie set. A molecule with no condition is in no part.
    """
    if not each_condition:
        return (ScanPart(_ALL, version.molecules),)
    by: dict[tuple[str, str, str], list[FrozenMolecule]] = {}
    for m in version.molecules:
        if m.group:
            by.setdefault((m.group, "", ""), []).append(m)
        elif m.condition_id:
            by.setdefault(("", m.project, m.condition_id), []).append(m)
    parts = [ScanPart(g, tuple(rows), g, ref, cid) for (g, ref, cid), rows in by.items()]
    return _labelled(parts, _paths(version))


def group_of_condition(version: AnalysisSetVersion, text: str) -> str:
    """Return the condition group that holds the condition ``text``, or ``""`` (a read).

    ``text`` is a condition id or a construct. A scan fits a group as one condition, so a
    condition in a group has no fit of its own.
    """
    from tether.project.conditions import read_condition_keys  # noqa: PLC0415

    grouped = {(m.project, m.condition_id): m.group for m in version.molecules if m.group}
    paths = _paths(version)
    known = {ref: read_condition_keys(paths[ref]) for ref in {ref for ref, _ in grouped}}
    for (ref, condition_id), group in grouped.items():
        key = known[ref].get(condition_id)
        if text == condition_id or (key is not None and text == key.construct_variant):
            return group
    return ""


def _labelled(parts: list[ScanPart], paths: Mapping[str, Path]) -> tuple[ScanPart, ...]:
    """Give each part a label that no other part has (#2445).

    A group has its name. A condition in no group has its construct, and more words only where
    two labels are equal: its other fields, its project, and then its [`ScanPart.key`][].
    """
    from tether.project.conditions import condition_words, read_condition_keys  # noqa: PLC0415

    known = {ref: read_condition_keys(paths[ref]) for ref in {p.project for p in parts} - {""}}
    words = [
        (p.group, "", "", "")
        if p.group
        else (
            *condition_words(known[p.project].get(p.condition_id), p.condition_id),
            paths[p.project].stem,
            p.key,
        )
        for p in parts
    ]
    levels = [[" ".join(filter(None, w[:n])) for w in words] for n in (1, 2, 3)]
    # How many of its words each label has.
    used = [
        next((n for n, t in enumerate(levels, 1) if t.count(t[i]) == 1), len(levels))
        for i in range(len(parts))
    ]
    while True:
        labels = [" ".join(filter(None, w[:n])) for w, n in zip(words, used, strict=True)]
        # A longer label can be the construct of another condition, so all are compared again.
        # Of the parts with one label, those with the fewest words get more.
        fewest: dict[str, int] = {}
        for label, n in zip(labels, used, strict=True):
            fewest[label] = min(n, fewest.get(label, n))
        longer = [
            n < len(w) and n == fewest[label] and labels.count(label) > 1
            for w, label, n in zip(words, labels, used, strict=True)
        ]
        if not any(longer):
            break
        used = [n + more for n, more in zip(used, longer, strict=True)]
    # Only a group can still have the label of a condition: its name can be any text.
    return tuple(
        replace(p, label=a if p.group or labels.count(a) == 1 else free_name(a, labels))
        for p, a in zip(parts, labels, strict=True)
    )


def candidate_name(label: str, family: str, nstates: int, taken: Collection[str]) -> str:
    """Return the name of a new candidate, for example ``WT_vbconhmm_K3``.

    A character of ``label`` that is not a letter, a digit, ``_``, ``.``, ``+`` or ``-``
    becomes ``-``. A name in ``taken`` gets the next free number.
    """
    return free_name(f"{readable_name(label)}_{family}_K{nstates}", taken)


def readable_name(label: str) -> str:
    """Return ``label`` with ``-`` for each character that the name of a fit cannot have."""
    return re.sub(r"[^\w.+-]", "-", label)


def free_name(base: str, taken: Collection[str]) -> str:
    """Return ``base``, or ``base`` with the next free number when ``taken`` has it."""
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    return name


def read_fit_input(version: AnalysisSetVersion, molecules: Sequence[FrozenMolecule]) -> FitInput:
    """Read the traces of exactly ``molecules``, by ``molecule_id``, from their projects.

    The frames are the ones the version froze. Raises ``KeyError`` for a molecule that its
    project no longer holds, and
    [`AnalysisSetOutdated`][tether.project.analysis_sets.AnalysisSetOutdated] when a project
    changed after the freeze, so the traces read are the ones of the version.
    """
    from tether.imaging.extract import read_molecules, read_traces  # noqa: PLC0415
    from tether.project.idealize import (  # noqa: PLC0415
        _resolve_quantity,
        input_provenance_hash,
    )

    layers = _resolve_quantity(_QUANTITY)
    paths = _paths(version)
    pieces: list[np.ndarray] = []
    hashes: list[str] = []
    stores: dict[str, Any] = {}
    for m in molecules:
        if m.project not in stores:
            table = read_molecules(paths[m.project])
            traces = read_traces(paths[m.project])
            rows = {_text(i): n for n, i in enumerate(table["molecule_id"])}
            stores[m.project] = (table, [traces[layer] for layer in layers], rows)
        table, (donor, acceptor), rows = stores[m.project]
        if m.molecule_id not in rows:
            raise KeyError(f"no molecule {m.molecule_id} in {paths[m.project].name}")
        row = table[rows[m.molecule_id]]
        trace = np.stack(
            [np.asarray(a[rows[m.molecule_id]], dtype="float64") for a in (donor, acceptor)],
            axis=-1,
        )
        first, last = m.window
        pieces.append(trace)
        hashes.append(
            input_provenance_hash(
                trace[first:last, 0],
                trace[first:last, 1],
                quantity=_QUANTITY,
                alpha=float(row["alpha"]),
                gamma=float(row["gamma"]),
                correction_method=_text(row["correction_method"]),
                pre=first,
                post=last,
            )
        )
    scan_version(version.owner_path, version.set_id, version.version)
    raw = np.zeros((len(pieces), max(len(p) for p in pieces), 2))
    for out, trace in zip(raw, pieces, strict=True):
        out[: len(trace)] = trace
    return FitInput(raw, np.array([m.window for m in molecules], dtype="int64"), tuple(hashes))


# --- the stored candidates ----------------------------------------------------------------------


def _paths_of(result: IdealizationResult, family: str) -> tuple[np.ndarray, np.ndarray]:
    """Return the idealized levels and the state path of each molecule.

    A family with no shared states counts the states of each molecule on its own.
    """
    from tether.idealize.driver import NO_STATE, path_by_frame  # noqa: PLC0415
    from tether.project.idealize import (  # noqa: PLC0415
        PER_TRACE_MODEL_TYPES,
        _idealized_and_paths,
    )

    if family not in PER_TRACE_MODEL_TYPES:
        return _idealized_and_paths(result)
    if result.model.idealized is None or not result.state_paths:
        raise ValueError("the fit gave no state path (a failed fit)")
    idealized = path_by_frame(result.model.idealized, "idealized", "the fitted model")
    paths = np.full(idealized.shape, NO_STATE, dtype="int64")
    for row, path in result.state_paths.items():
        paths[row] = path
    return idealized, paths


def write_scan_candidate(
    project: Project,
    name: str,
    *,
    version: AnalysisSetVersion,
    part: ScanPart,
    data: FitInput,
    result: IdealizationResult,
    facts: ScanFitFacts,
    write_guard: Callable[[], None] | None = None,
) -> None:
    """Store one fit as the candidate ``name``, with its recorded input (edge 23).

    Both are published in one staged copy of the project, or not at all. Raises
    ``FileExistsError`` when a candidate or a model has the name, ``ValueError`` for a fit
    with no state path, and ``LockedError`` when ``project`` does not hold the writer lock.
    """
    import h5py  # noqa: PLC0415

    from tether.project import idealize as core  # noqa: PLC0415
    from tether.project import jobs  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415
    from tether.project.correction_versions import _epoch_guard  # noqa: PLC0415
    from tether.project.jobs import _app_version, _now  # noqa: PLC0415

    model = result.model
    idealized, state_paths = _paths_of(result, facts.family)
    if len(idealized) != len(part.molecules):
        raise ValueError(
            f"the fit has {len(idealized)} molecules, and {len(part.molecules)} were given to it"
        )
    score, score_type = score_of(model)
    stored = core.StoredIdealization(
        model_name=name,
        model_type=facts.family,
        nstates=model.nstates,
        means=model.means,
        variances=model.variances,
        tmatrix=model.tmatrix,
        norm_tmatrix=model.norm_tmatrix,
        elbo=model.elbo if model.elbo is not None and np.isfinite(model.elbo) else None,
        idealized=idealized,
        state_paths=state_paths,
        molecule_keys=[m.molecule_key for m in part.molecules],
        molecule_ids=[m.molecule_id for m in part.molecules],
        input_hashes=list(data.hashes),
        intensity_quantity=_QUANTITY,
        nstates_selected_by="fixed",
        elbo_by_nstates=None,
        app_version=_app_version(),
        created_utc=_now(),
        rates=model.rates,
        pi=model.pi,
        frac=model.frac,
        priors=model.priors,
    )
    states = facts.states
    attrs: dict[str, object] = {
        "scan_id": facts.scan_id,
        "job_id": facts.job_id,
        "set_id": version.set_id,
        "set_version": version.version,
        "set_version_identity": version.identity,
        "scope": part.scope,
        "condition_label": part.label,
        "condition_group": part.group,
        "condition_project": part.project,
        "condition_id": part.condition_id,
        "tmaven_type": model.model_type,
        "nstates_asked": facts.nstates,
        "settings": json.dumps(dict(facts.settings), sort_keys=True),
        "seed": facts.seed,
        "score_type": score_type,
        "seconds": facts.seconds,
        "sd_source": states.sd_source,
        "n_molecules_fitted": states.n_molecules,
        "n_frames": states.n_frames,
    }
    if score is not None:
        attrs["score"] = score
    if facts.iterations is not None:
        attrs["iterations"] = facts.iterations
    with _transition_lock(project.path):
        guard = _epoch_guard(project, write_guard)
        with guarded_project_write(project.path, write_guard=guard, label="scan") as staged:
            with h5py.File(staged, "r+") as f:
                if name in f[_SETTINGS].get(_CANDIDATES, ()) or name in f["idealization"]:
                    raise FileExistsError(f"{project.path.name} already has a fit named {name!r}")
                g = f[_SETTINGS].require_group(_CANDIDATES).create_group(name)
                core._fill_model_group(g, stored, model.dtype, attrs)
                refs = [m.project for m in part.molecules]
                g.create_dataset("project", data=refs, dtype=h5py.string_dtype(encoding="utf-8"))
                for field, values in _state_columns(states).items():
                    g.create_dataset(field, data=np.asarray(values, dtype="float64"))
            recorded = {(_VERSION_NODE, version.instance): version.identity}
            jobs.record_inputs_in(staged, _NODE, _instance(name), recorded, write_guard=guard)


def _state_columns(states: StateTable) -> dict[str, tuple[float, ...]]:
    return {
        "table_mean": states.means,
        "table_sd": states.sds,
        "table_population": states.populations,
    }


def read_scan_candidates(path: str | Path) -> list[ScanCandidate]:
    """Return every candidate of the project at ``path``, the oldest first (a read)."""
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        groups = f[_SETTINGS].get(_CANDIDATES, {})
        found = [_candidate(name, groups[name]) for name in groups]
    return sorted(found, key=lambda c: (c.created_utc, c.name))


def _candidate(name: str, g: Any) -> ScanCandidate:
    a = dict(g.attrs)
    states = StateTable(
        *(tuple(g[field][()].tolist()) for field in ("table_mean", "table_sd", "table_population")),
        sd_source=_text(a["sd_source"]),
        n_molecules=int(a["n_molecules_fitted"]),
        n_frames=int(a["n_frames"]),
    )
    columns = ([_text(v) for v in g[field][()]] for field in ("project", "molecule_id"))
    hashes = [_text(v) for v in g["input_hash"][()]]
    return ScanCandidate(
        name=name,
        set_id=_text(a["set_id"]),
        version=int(a["set_version"]),
        version_identity=_text(a["set_version_identity"]),
        part=ScanPart(
            _text(a["condition_label"]),
            (),
            _text(a["condition_group"]),
            _text(a["condition_project"]),
            _text(a["condition_id"]),
        ),
        facts=ScanFitFacts(
            scan_id=_text(a["scan_id"]),
            job_id=_text(a["job_id"]),
            family=_text(a["type"]),
            nstates=int(a["nstates_asked"]),
            seed=int(a["seed"]),
            settings=json.loads(_text(a["settings"])),
            iterations=int(a["iterations"]) if "iterations" in a else None,
            seconds=float(a["seconds"]),
            states=states,
        ),
        model_type=_text(a["tmaven_type"]),
        nstates_fit=int(a["nstates"]),
        score=float(a["score"]) if "score" in a else None,
        score_type=_text(a["score_type"]),
        molecules=tuple(zip(*columns, hashes, strict=True)),
        created_utc=_text(a["created_utc"]),
        app_version=_text(a["app_version"]),
    )


def read_scan_model(path: str | Path, name: str) -> StoredIdealization:
    """Return the model of the candidate ``name``, with its paths; ``KeyError`` if absent."""
    import h5py  # noqa: PLC0415

    from tether.project.idealize import _stored_model  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        groups = f[_SETTINGS].get(_CANDIDATES, {})
        if name not in groups:
            raise KeyError(f"no scan candidate {name!r} in {Path(path).name}")
        return _stored_model(groups[name], name, f"{Path(path).name}, candidate {name!r}")


def stale_reasons(
    path: str | Path, candidates: Iterable[ScanCandidate]
) -> dict[str, tuple[str, ...]]:
    """Return why each candidate is stale, by name; an empty tuple for a current one (a read).

    By the rules of ADR-0103: a stale mark, a later version of the set, or a molecule whose
    traces, window or factors are not the ones of the fit. Nobody can say the last of a project
    that cannot be read, so that is a reason too.
    """
    from tether.project.jobs import read_stale_marks  # noqa: PLC0415

    candidates = list(candidates)
    marks = {m.instance: m.event for m in read_stale_marks(path) if m.node == _NODE}
    links = read_project_links(path)
    latest: dict[str, int] = {}
    wanted: dict[str, set[str]] = {}
    for c in candidates:
        for ref, molecule_id, _ in c.molecules:
            wanted.setdefault(ref, set()).add(molecule_id)
    # One project at a time: a fit can span linked projects that do not fit in memory together.
    changed: dict[tuple[str, str], list[str]] = {}
    for ref, ids in wanted.items():
        store = _open_store(Path(path), ref, links, ids)
        for c in candidates:
            rows = [(i, h) for r, i, h in c.molecules if r == ref]
            changed[c.name, ref] = _changed(store, rows) if rows else []
    out = {}
    for c in candidates:
        why = []
        if c.set_id not in latest:
            versions = read_analysis_set_versions(path, c.set_id)
            latest[c.set_id] = versions[-1].version if versions else c.version
        if latest[c.set_id] != c.version:
            why.append(f"the analysis set has version {latest[c.set_id]}, not {c.version}")
        elif c.instance in marks:
            why.append(marks[c.instance])
        for ref in dict.fromkeys(ref for ref, _, _ in c.molecules):
            why += changed[c.name, ref]
        out[c.name] = tuple(why)
    return out


def _open_store(
    owner: Path, ref: str, links: Mapping[str, Any], ids: Collection[str]
) -> tuple[str, Any]:
    """Return the name of a project and the rows and traces of ``ids``, or why it cannot be read."""
    from tether.project.analysis_sets import _is_linked, _unavailable  # noqa: PLC0415

    if ref == OWNER:
        return "this project", _rows_of(owner, ids)
    if ref not in links:
        return ref, "is not linked"
    path = links[ref].path
    try:
        why = _unavailable(path)
        if why is None and not _is_linked(path, links[ref]):
            why = "is not the project that was linked: its checksum differs"
        return path.name, why or _rows_of(path, ids)
    except OSError as exc:
        return path.name, f"cannot be read ({exc})"


def _rows_of(path: Path, ids: Collection[str]) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Read the rows from the first to the last of ``ids``, and only the layers that a fit reads."""
    import h5py  # noqa: PLC0415

    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.idealize import _resolve_quantity  # noqa: PLC0415

    table = read_molecules(path)
    at = [n for n, i in enumerate(table["molecule_id"]) if _text(i) in ids]
    span = slice(at[0], at[-1] + 1) if at else slice(0)
    with h5py.File(path, "r") as f:
        layers = f["traces"]
        return table[span], {
            k: layers[k][span] for k in _resolve_quantity(_QUANTITY) if k in layers
        }


def _changed(store: tuple[str, Any], rows: list[tuple[str, str]]) -> list[str]:
    from tether.project.idealize import StalenessStamp, _stale_rows  # noqa: PLC0415

    name, data = store
    if isinstance(data, str):
        return [f"{name} {data}"]
    stamp = StalenessStamp([i for i, _ in rows], [h for _, h in rows], _QUANTITY)
    n = len(_stale_rows(*data, stamp))
    return [f"{name}: {n} of {len(rows)} molecule(s) changed since the fit"] if n else []


def require_current_candidate(path: str | Path, name: str) -> ScanCandidate:
    """Return the candidate ``name`` when it can be the active fit (a read).

    A stale candidate never supplies a current result (ADR-0103), so it raises
    [`CandidateStale`][] with the reasons. ``KeyError`` when there is no such candidate.
    """
    for candidate in read_scan_candidates(path):
        if candidate.name == name:
            reasons = stale_reasons(path, [candidate])[name]
            if reasons:
                raise CandidateStale(f"the candidate {name} is stale: {'; '.join(reasons)}")
            return candidate
    raise KeyError(f"no scan candidate {name!r} in {Path(path).name}")
