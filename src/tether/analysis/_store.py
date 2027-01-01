# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared ``.tether`` readers for the analysis population views (PRD §7.7).

Analysis pools per-frame quantities over the *non-rejected* population (§7.5),
a different selection contract from [`tether.project.idealize`][] (which takes
explicit ``molecule_keys``). The ``/traces`` layer names are schema-frozen
(PRD §5) and the analysis-window fallback mirrors
``tether.project.idealize._windows`` semantics.

This is the one place that pools projects (ADR-0183). A
[`PooledProjects`][tether.project.analysis_sets.PooledProjects] stands for the projects of one
condition group of an analysis set. Each reader here reads its projects in turn and returns one
list, so the caller computes one result from all the molecules.
"""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np

from tether.analysis.selection import MoleculeSelection, resolve_selection
from tether.project.trace_layers import INTENSITY_QUANTITY_LAYERS as QUANTITY_KEYS

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from os import PathLike
    from pathlib import Path

    from tether.analysis.selection import Selection
    from tether.project.core import Project
    from tether.project.idealize import StoredIdealization

    ProjectRef = Project | str | PathLike[str]

__all__ = [
    "QUANTITY_KEYS",
    "ReadCohort",
    "ReadRow",
    "fresh_selection",
    "record_reads",
    "resolve_quantity",
    "selections_by_condition",
    "stored_model_type",
    "windowed_channels",
    "windowed_channels_with_factors",
    "windowed_channels_with_keys",
    "windowed_state_and_channels",
    "windowed_state_and_channels_with_movies",
    "windowed_states",
    "windowed_states_with_movies",
]


class ReadRow(NamedTuple):
    """Which molecule one returned array is of, and the stored frame it starts at (#662).

    ``row`` is its row in ``/molecules``.
    """

    row: int
    molecule_id: str
    molecule_key: str
    first_frame: int


@dataclass
class ReadCohort:
    """The ``molecule_id`` values that the readers of this module returned (#2121).

    ``uncorrected_ids`` are those that ``windowed_channels_with_factors`` returned with no
    valid correction, which a histogram of corrected E leaves out. They are not in
    ``molecule_ids``. ``rows`` has one [`ReadRow`][] for each returned array, in the same
    order, so a caller can tell which molecule an array is of (#662). ``fingerprint`` tells
    two reads apart by what they returned. ``movie_ids`` is the ``movie_id`` of each molecule
    read, by ``molecule_id``: ``""`` for one with no linked movie (#946). In a read of several
    projects, each id of a linked project has the reference of its project in front (ADR-0183).
    """

    molecule_ids: set[str] = field(default_factory=set)
    uncorrected_ids: set[str] = field(default_factory=set)
    movie_ids: dict[str, str] = field(default_factory=dict)
    rows: list[ReadRow] = field(default_factory=list)
    _hash: Any = field(default_factory=hashlib.sha256, repr=False, compare=False)

    def note(self, *parts: object) -> None:
        """Add ``parts``, arrays or plain values, to what ``fingerprint`` covers."""
        for part in parts:
            if isinstance(part, np.ndarray):
                self._hash.update(f"{part.dtype.str}{part.shape}".encode())
                self._hash.update(np.ascontiguousarray(part).tobytes())
            else:
                self._hash.update(f"{part!r};".encode())

    @property
    def fingerprint(self) -> str:
        """The SHA-256 of all that was read: equal for two reads that returned the same data.

        It covers, for each returned molecule in order, its ``molecule_id``, its first frame
        and its arrays, and also the correction factors and the state means that were read. So
        it changes when two molecules trade their data, which no pooled count shows.
        """
        return str(self._hash.hexdigest())


# The cohort that the readers add to. A ContextVar, not a module global, so two threads that
# compute two plots never add to each other's cohort.
_COHORT: ContextVar[ReadCohort | None] = ContextVar("tether_analysis_read_cohort", default=None)


@contextmanager
def record_reads() -> Iterator[ReadCohort]:
    """Yield a [`ReadCohort`][] that holds each molecule read inside the ``with`` block.

    The ids come from the same read of ``/molecules`` as the returned arrays, so a store that
    is replaced afterwards does not change them. A nested block takes the reads inside it: the
    outer block does not hold them.
    """
    cohort = ReadCohort()
    token = _COHORT.set(cohort)
    try:
        yield cohort
    finally:
        _COHORT.reset(token)


def _note_read(molecules: np.ndarray, row: int, first_frame: int, *arrays: np.ndarray) -> None:
    cohort = _COHORT.get()
    if cohort is not None:
        molecule_id = _to_str(molecules["molecule_id"][row])
        cohort.molecule_ids.add(molecule_id)
        cohort.movie_ids[molecule_id] = _to_str(molecules["movie_id"][row])
        key = _to_str(molecules["molecule_key"][row])
        cohort.rows.append(ReadRow(int(row), molecule_id, key, first_frame))
        cohort.note(molecule_id, first_frame, *arrays)


def resolve_quantity(quantity: str) -> tuple[str, str]:
    """Map an ``intensity_quantity`` key to its (donor, acceptor) ``/traces`` layers."""
    try:
        return QUANTITY_KEYS[quantity]
    except KeyError:
        raise ValueError(
            f"intensity_quantity must be one of {sorted(QUANTITY_KEYS)}, got {quantity!r}"
        ) from None


def stored_model_type(project: ProjectRef, model_name: str) -> str:
    """Return the stored type of ``/idealization/{model_name}``, or raise ``KeyError``."""
    import h5py

    from tether.project.core import Project as _Project
    from tether.project.idealize import _model_group

    path = project.path if isinstance(project, _Project) else project
    with h5py.File(path, "r") as f:
        return _to_str(_model_group(f, model_name, path).attrs.get("type", ""))


class _Part(NamedTuple):
    """One project file that a reader opens, and what it reads there."""

    project: Project
    keys: list[str] | None
    #: What is in front of each id of the project in a pooled read.
    prefix: str = ""
    #: For a pooled read: the file that has the model, and what the model calls this project.
    fit_of: tuple[Path, str | None] | None = None


def _parts(project: ProjectRef, molecule_keys: Selection) -> list[_Part]:
    """Return each project that a read of ``project`` opens, with the keys it reads there."""
    from tether.project.analysis_sets import PooledProjects
    from tether.project.core import Project as _Project

    proj = project if isinstance(project, _Project) else _Project.open(project)
    if not isinstance(proj, PooledProjects):
        return [_Part(proj, resolve_selection(molecule_keys, proj))]
    if not isinstance(molecule_keys, MoleculeSelection):
        raise TypeError(
            "several projects are read with the analysis-set version or series that they are "
            "of, because a list of keys does not say which project each one is in"
        )
    return [
        _Part(
            part.project,
            resolve_selection(molecule_keys, part.project),
            part.prefix,
            (proj.path, part.fit_ref),
        )
        for part in proj.parts
    ]


@dataclass(frozen=True)
class _PartKeys:
    """The keys of each project of a pooled read, by the path of the project."""

    by_path: dict[Path, list[str]]

    def molecule_keys_in(self, project: Project) -> list[str]:
        return self.by_path.get(project.path, [])


def selections_by_condition(
    project: ProjectRef,
    molecule_keys: Selection,
    conditions_of: Callable[[Project], Mapping[str, Iterable[str]]],
) -> dict[str, Selection]:
    """Return the selected molecules of each condition, for a read of ``project``.

    ``conditions_of`` names the keys of each condition in one project. A condition with no
    selected molecule is left out. One that is in several projects is one entry (ADR-0183).
    """
    found: dict[str, dict[Path, list[str]]] = {}
    parts = _parts(project, molecule_keys)
    for part in parts:
        wanted = None if part.keys is None else set(part.keys)
        for condition, keys in conditions_of(part.project).items():
            chosen = [k for k in keys if wanted is None or k in wanted]
            if chosen:
                found.setdefault(condition, {})[part.project.path] = chosen
    if len(parts) == 1 and parts[0].fit_of is None:
        return {condition: keys[parts[0].project.path] for condition, keys in found.items()}
    return {condition: _PartKeys(keys) for condition, keys in found.items()}


def _read_molecules(part: _Part) -> np.ndarray:
    """Read ``/molecules`` of one project, with the ids that a pooled read gives them."""
    from tether.imaging.extract import read_molecules

    molecules = read_molecules(part.project.path)
    if part.prefix:
        for name in ("molecule_id", "movie_id"):
            ids = [_to_str(i) for i in molecules[name]]
            molecules[name] = [f"{part.prefix}{i}" if i else "" for i in ids]
    return molecules


def _read_model(part: _Part, model_name: str) -> StoredIdealization:
    """Read the rows of a model that are of one project.

    Raises ``ValueError`` in a pooled read when the model has no selected molecule of the
    project: the result would leave the project out.
    """
    import h5py

    from tether.project.idealize import _model_group, _stored_model, read_idealization

    if part.fit_of is None:
        return read_idealization(part.project, model_name)
    path, ref = part.fit_of
    if part.prefix:
        with h5py.File(path, "r") as f:
            g = _model_group(f, model_name, path)
            stored = _stored_model(g, model_name, f"{path.name}, model {model_name!r}")
            refs = [_to_str(r) for r in g["project"][()]] if "project" in g else []
        mine = [i for i, r in enumerate(refs) if r == ref]
        stored = replace(
            stored,
            state_paths=stored.state_paths[mine],
            idealized=None,
            molecule_keys=[stored.molecule_keys[i] for i in mine],
            molecule_ids=[part.prefix + stored.molecule_ids[i] for i in mine],
            input_hashes=[stored.input_hashes[i] for i in mine],
        )
    else:
        stored = read_idealization(part.project, model_name)
    if part.keys and not set(part.keys) & set(stored.molecule_keys):
        raise ValueError(
            f"the model {model_name!r} of {path.name} has no molecule of "
            f"{part.project.path.name}. Fit the condition group in one scan of the analysis "
            "set, and use its active fit"
        )
    return stored


def fresh_selection(
    project: ProjectRef,
    model_name: str,
    molecule_keys: Selection,
    include_stale: bool,
) -> Selection:
    """The selection a model-derived view reads: resolved, then cut to fresh keys.

    Resolves ``molecule_keys`` ([`resolve_selection`][tether.analysis.selection.resolve_selection])
    and, unless ``include_stale``, keeps only the keys whose
    ``/idealization/{model_name}`` fit is still fresh
    ([`live_molecule_keys`][tether.project.idealize.live_molecule_keys], PRD §5.1). ``None`` with
    ``include_stale=False`` becomes the model's live keys. The one freshness rule of
    every population function that reads ``/idealization`` (ADR-0109).

    For several projects (ADR-0183) the result is a selection that names the keys of each one.
    """
    from tether.project.analysis_sets import PooledProjects
    from tether.project.idealize import _stale_keys_for, live_molecule_keys

    if isinstance(project, PooledProjects):
        chosen = {}
        for part in _parts(project, molecule_keys):
            keys = part.keys or []
            if not include_stale:
                stored = _read_model(part, model_name)
                live = set(stored.molecule_keys) - set(_stale_keys_for(project.path, stored))
                keys = [k for k in keys if k in live]
            chosen[part.project.path] = keys
        return _PartKeys(chosen)
    keys = resolve_selection(molecule_keys, project)
    if include_stale:
        return keys
    live = live_molecule_keys(project, model_name)
    if keys is None:
        return live
    live_set = set(live)
    return [k for k in keys if k in live_set]


def _to_str(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def windowed_channels_with_keys(
    project: ProjectRef,
    molecule_keys: Selection,
    intensity_quantity: str,
    include_rejected: bool,
) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """Per-molecule ``(molecule_key, donor, acceptor)`` slices over the analysis window.

    Reads ``/molecules`` + ``/traces``, keeps the non-rejected population (unless
    ``include_rejected``), optionally intersects with ``molecule_keys``, and slices
    each kept molecule to its ``analysis_window`` — falling back to ``frame_range``
    when unset ``[0, 0]`` (matching idealization). Returns store order, each row tagged
    with its ``molecule_key`` for per-molecule views (the anticorrelation-event finder).
    `windowed_channels` is the key-less projection of this.

    Raises
    ------
    ValueError
        The store lacks the requested trace layer.
    """
    return [
        (_to_str(record["molecule_key"]), donor, acceptor)
        for record, donor, acceptor in _windowed_rows(
            project, molecule_keys, intensity_quantity, include_rejected
        )
    ]


def windowed_channels_with_factors(
    project: ProjectRef,
    molecule_keys: Selection,
    intensity_quantity: str,
    include_rejected: bool,
) -> list[tuple[np.ndarray, np.ndarray, tuple[float, float] | None]]:
    """Per-molecule ``(donor, acceptor, factors)`` over the analysis window (#362).

    The same reading, curation filter, selection and window fallback as
    `windowed_channels_with_keys`, in store order. ``factors`` is the ``(α, γ)`` the
    molecule's corrected E applies, or ``None`` when it carries no valid correction
    ([`applied_factors`][tether.project.correct.applied_factors]): its E is then apparent E.

    Raises
    ------
    ValueError
        The store lacks the requested trace layer.
    """
    from tether.project.correct import applied_factors

    cohort = _COHORT.get()
    out: list[tuple[np.ndarray, np.ndarray, tuple[float, float] | None]] = []
    for record, donor, acceptor in _windowed_rows(
        project, molecule_keys, intensity_quantity, include_rejected
    ):
        factors = applied_factors(
            float(record["alpha"]),
            float(record["gamma"]),
            _to_str(record["correction_method"]),
        )
        if factors is None and cohort is not None:
            uncorrected = _to_str(record["molecule_id"])
            cohort.molecule_ids.discard(uncorrected)
            cohort.uncorrected_ids.add(uncorrected)
        if cohort is not None:
            cohort.note(factors)
        out.append((donor, acceptor, factors))
    return out


def _windowed_rows(
    project: ProjectRef,
    molecule_keys: Selection,
    intensity_quantity: str,
    include_rejected: bool,
) -> list[tuple[np.void, np.ndarray, np.ndarray]]:
    """Each kept ``/molecules`` record with its ``(donor, acceptor)`` window, in store order."""
    return [
        row
        for part in _parts(project, molecule_keys)
        for row in _windowed_rows_of(part, intensity_quantity, include_rejected)
    ]


def _windowed_rows_of(
    part: _Part, intensity_quantity: str, include_rejected: bool
) -> list[tuple[np.void, np.ndarray, np.ndarray]]:
    from tether.imaging.extract import read_traces
    from tether.project.labels import curation_filter_mask

    path = part.project.path
    donor_key, acceptor_key = resolve_quantity(intensity_quantity)

    molecules = _read_molecules(part)
    if molecules.shape[0] == 0:
        return []
    traces = read_traces(path)
    for key in (donor_key, acceptor_key):
        if key not in traces:
            raise ValueError(
                f"{path.name}/traces has no {key!r} layer "
                f"(intensity_quantity={intensity_quantity!r})"
            )

    keep = curation_filter_mask(molecules, include_rejected=include_rejected)
    if part.keys is not None:
        wanted = set(part.keys)
        selected = np.array([_to_str(k) in wanted for k in molecules["molecule_key"]], dtype=bool)
        keep = keep & selected
    rows = np.nonzero(keep)[0]

    donor_all = traces[donor_key]
    acceptor_all = traces[acceptor_key]
    analysis_window = molecules["analysis_window"]
    frame_range = molecules["frame_range"]

    out: list[tuple[np.void, np.ndarray, np.ndarray]] = []
    for i in rows:
        lo, hi = int(analysis_window[i][0]), int(analysis_window[i][1])
        if hi <= lo:  # unset [0, 0] -> native extent (mirrors idealize._windows)
            lo, hi = int(frame_range[i][0]), int(frame_range[i][1])
        donor = np.asarray(donor_all[i, lo:hi], dtype=np.float64)
        acceptor = np.asarray(acceptor_all[i, lo:hi], dtype=np.float64)
        out.append((molecules[i], donor, acceptor))
        _note_read(molecules, i, lo, donor, acceptor)
    return out


def windowed_channels(
    project: ProjectRef,
    molecule_keys: Selection,
    intensity_quantity: str,
    include_rejected: bool,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Per-molecule ``(donor, acceptor)`` intensity slices over the analysis window.

    The key-less projection of `windowed_channels_with_keys` (same reading,
    curation filter, ``molecule_keys`` selection, and window fallback; store order).

    Raises
    ------
    ValueError
        The store lacks the requested trace layer.
    """
    return [
        (donor, acceptor)
        for _key, donor, acceptor in windowed_channels_with_keys(
            project, molecule_keys, intensity_quantity, include_rejected
        )
    ]


def windowed_state_and_channels(
    project: ProjectRef,
    model_name: str,
    molecule_keys: Selection,
    intensity_quantity: str,
    include_rejected: bool,
) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Per-molecule ``(state_path, donor, acceptor)`` slices over the idealized window.

    Pairs a persisted ``/idealization/{model_name}`` model's per-molecule Viterbi
    **state path** ([`tether.idealize.NO_STATE`][] = ``-1`` outside the window)
    with the *observed* ``/traces`` intensities of the **same** molecule and frames —
    the substrate the transition-aligned (post-synchronized) analysis views need
    (A2b heatmap; the coming TDP / dwell fits). Both arrays are sliced to the
    model's idealized extent (the contiguous run of
    non-[`NO_STATE`][tether.idealize.driver.NO_STATE]
    frames — the window the fit actually covered, robust to a later window edit) and
    re-based to frame 0, so ``state_path[t]`` and the intensities at ``t`` refer to
    the same frame.

    The idealization is joined to ``/molecules`` on ``molecule_id`` (the **unique**
    per-molecule identity — the ``molecule_key`` is not unique, §7.10), then the
    §7.5 curation filter and the optional ``molecule_keys`` selection are applied.
    A molecule whose idealized extent runs past the width of the ``/traces`` arrays
    is skipped rather than misaligned — the honest answer, never a fabricated
    pairing. That width is store-wide and zero-padded to the experiment-max frame
    count, not trimmed per molecule, so a re-extraction that shortened *this*
    molecule alone does **not** trip the guard: the vanished frames are read out of
    its zero pad. Rows are returned in idealization (fit) order.

    Parameters
    ----------
    project
        A [`Project`][tether.project.core.Project] or a path to a ``.tether`` store.
    model_name
        Which ``/idealization/{model_name}`` supplies the state paths.
    molecule_keys
        Restrict to molecules with one of these ``molecule_key`` values (``None`` =
        all); intersected with the curation filter.
    intensity_quantity
        Which ``/traces`` layers feed the returned intensities: ``"corrected"`` or
        ``"raw"`` (see `resolve_quantity`).
    include_rejected
        If ``True``, keep rejected molecules; else exclude them (§7.5 default).

    Returns
    -------
    list of (state_path, donor, acceptor)
        ``state_path`` is int64 (still carrying any interior
        [`NO_STATE`][tether.idealize.driver.NO_STATE] gap); ``donor``/``acceptor`` are float64.
        All three share one length (the molecule's idealized-window extent). Empty
        when the model idealizes no kept molecule.

    Raises
    ------
    KeyError
        No ``/idealization/{model_name}`` in the store.
    ValueError
        The store lacks the requested trace layer.
    """
    return [
        (state, donor, acceptor)
        for _movie, state, donor, acceptor in windowed_state_and_channels_with_movies(
            project, model_name, molecule_keys, intensity_quantity, include_rejected
        )
    ]


def windowed_state_and_channels_with_movies(
    project: ProjectRef,
    model_name: str,
    molecule_keys: Selection,
    intensity_quantity: str,
    include_rejected: bool,
) -> list[tuple[str, np.ndarray, np.ndarray, np.ndarray]]:
    """`windowed_state_and_channels` with the ``movie_id`` of each molecule before its arrays."""
    return [
        row
        for part in _parts(project, molecule_keys)
        for row in _states_and_channels_of(part, model_name, intensity_quantity, include_rejected)
    ]


def _states_and_channels_of(
    part: _Part, model_name: str, intensity_quantity: str, include_rejected: bool
) -> list[tuple[str, np.ndarray, np.ndarray, np.ndarray]]:
    from tether.idealize import NO_STATE
    from tether.imaging.extract import read_traces
    from tether.project.labels import curation_filter_mask

    path = part.project.path
    donor_key, acceptor_key = resolve_quantity(intensity_quantity)

    molecules = _read_molecules(part)
    if molecules.shape[0] == 0:
        return []
    traces = read_traces(path)
    for key in (donor_key, acceptor_key):
        if key not in traces:
            raise ValueError(
                f"{path.name}/traces has no {key!r} layer "
                f"(intensity_quantity={intensity_quantity!r})"
            )
    donor_all = traces[donor_key]
    acceptor_all = traces[acceptor_key]
    trace_len = int(donor_all.shape[1]) if donor_all.ndim == 2 else 0

    stored = _read_model(part, model_name)
    state_paths = np.asarray(stored.state_paths)
    if state_paths.ndim != 2 or state_paths.shape[0] == 0:
        return []

    # Join on molecule_id (unique); the molecule_key is not (§7.10). The last row
    # would win a duplicate id, but molecule_id is unique by construction.
    id_to_row = {_to_str(mid): j for j, mid in enumerate(molecules["molecule_id"])}
    accepted = curation_filter_mask(molecules, include_rejected=include_rejected)
    wanted = set(part.keys) if part.keys is not None else None
    molecule_key_col = molecules["molecule_key"]

    out: list[tuple[str, np.ndarray, np.ndarray, np.ndarray]] = []
    for i, mid in enumerate(stored.molecule_ids):
        j = id_to_row.get(_to_str(mid))
        if j is None or not bool(accepted[j]):
            continue
        if wanted is not None and _to_str(molecule_key_col[j]) not in wanted:
            continue
        state_full = np.asarray(state_paths[i], dtype=np.int64)
        valid = np.nonzero(state_full != NO_STATE)[0]
        if valid.size == 0:
            continue
        lo, hi = int(valid[0]), int(valid[-1]) + 1
        if hi > trace_len:  # state path outruns the shared (padded) /traces width -> skip
            continue
        state_win = np.asarray(state_full[lo:hi], dtype=np.int64)
        donor_win = np.asarray(donor_all[j, lo:hi], dtype=np.float64)
        acceptor_win = np.asarray(acceptor_all[j, lo:hi], dtype=np.float64)
        out.append((_to_str(molecules["movie_id"][j]), state_win, donor_win, acceptor_win))
        _note_read(molecules, j, lo, state_win, donor_win, acceptor_win)
    return out


def windowed_states(
    project: ProjectRef,
    model_name: str,
    molecule_keys: Selection,
    include_rejected: bool,
) -> list[np.ndarray]:
    """Per-molecule Viterbi **state-path** windows — the state alone, no ``/traces`` I/O.

    Like `windowed_state_and_channels` but returns only each kept molecule's
    int64 state path over its idealized window (the contiguous
    non-[`NO_STATE`][tether.idealize.driver.NO_STATE]
    run), for analyses that read the idealized *state* and never the observed signal
    (the TDP; the coming dwell fits). Skipping the ``/traces`` read avoids loading two
    channel datasets per molecule on large stores / interactive filter changes.

    Same ``molecule_id`` join, §7.5 curation filter, and ``molecule_keys`` selection
    as `windowed_state_and_channels`; rows in idealization (fit) order. There is
    **no** trace-length guard (there is no observed signal to misalign with — a state
    path outrunning a re-extracted trace is already STALE and excluded upstream by the
    fresh-idealizations filter).

    Parameters
    ----------
    project
        A [`Project`][tether.project.core.Project] or a path to a ``.tether`` store.
    model_name
        Which ``/idealization/{model_name}`` supplies the state paths.
    molecule_keys
        Restrict to these ``molecule_key`` values (``None`` = all), intersected with
        the curation filter.
    include_rejected
        If ``True`` keep rejected molecules; else exclude them (§7.5 default).

    Returns
    -------
    list of np.ndarray
        One int64 state-path window per kept molecule (still carrying any interior
        [`NO_STATE`][tether.idealize.driver.NO_STATE] gap). Empty when the model idealizes no kept
        molecule.

    Raises
    ------
    KeyError
        No ``/idealization/{model_name}`` in the store.
    """
    return [
        state
        for _movie, state in windowed_states_with_movies(
            project, model_name, molecule_keys, include_rejected
        )
    ]


def windowed_states_with_movies(
    project: ProjectRef,
    model_name: str,
    molecule_keys: Selection,
    include_rejected: bool,
) -> list[tuple[str, np.ndarray]]:
    """`windowed_states` with the ``movie_id`` of each molecule before its state path."""
    return [
        row
        for part in _parts(project, molecule_keys)
        for row in _states_of(part, model_name, include_rejected)
    ]


def _states_of(
    part: _Part, model_name: str, include_rejected: bool
) -> list[tuple[str, np.ndarray]]:
    from tether.idealize import NO_STATE
    from tether.project.labels import curation_filter_mask

    molecules = _read_molecules(part)
    if molecules.shape[0] == 0:
        return []

    stored = _read_model(part, model_name)
    state_paths = np.asarray(stored.state_paths)
    if state_paths.ndim != 2 or state_paths.shape[0] == 0:
        return []

    id_to_row = {_to_str(mid): j for j, mid in enumerate(molecules["molecule_id"])}
    accepted = curation_filter_mask(molecules, include_rejected=include_rejected)
    wanted = set(part.keys) if part.keys is not None else None
    molecule_key_col = molecules["molecule_key"]

    out: list[tuple[str, np.ndarray]] = []
    for i, mid in enumerate(stored.molecule_ids):
        j = id_to_row.get(_to_str(mid))
        if j is None or not bool(accepted[j]):
            continue
        if wanted is not None and _to_str(molecule_key_col[j]) not in wanted:
            continue
        state_full = np.asarray(state_paths[i], dtype=np.int64)
        valid = np.nonzero(state_full != NO_STATE)[0]
        if valid.size == 0:
            continue
        lo, hi = int(valid[0]), int(valid[-1]) + 1
        states = np.asarray(state_full[lo:hi], dtype=np.int64)
        out.append((_to_str(molecules["movie_id"][j]), states))
        _note_read(molecules, j, lo, states)
    cohort = _COHORT.get()
    if cohort is not None:  # the levels that a caller gives the states
        cohort.note(stored.means)
    return out
