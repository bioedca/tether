# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Store-integrated one-click idealization (PRD §5, §7.4; FR-IDEALIZE; ADR-0024).

This is the **headless** half of the M2 "one-click vbFRET from the dock" feature
(PRD §7.4): it turns a selection of extracted molecules in a ``.tether`` store
into a fitted idealization written back under the frozen ``/idealization`` group.
The GUI (``I`` key + Viterbi step overlay) is a thin layer over [`idealize_molecules`][]
and lands separately.

The pipeline is::

    read /molecules + /traces  ->  build an SMD over the selected molecules
      ->  run headless vbFRET / consensus VB-HMM via the isolated sidecar
      ->  (optional) pick the state count by maximum ELBO  [Bronson2009]
      ->  write /idealization/{model} with a per-molecule input-provenance hash

Two design points are load-bearing and homed in ADR-0024:

* **``/idealization/{model}`` is additive data.** The container group ``/idealization``
  is part of the M0-frozen §5 skeleton ([`tether.io.schema`][]); a *model* subgroup
  written here is per-record data, never a structural change, so ``schema-guard``
  stays green (the guard introspects an empty [`create_project`][tether.io.schema.create_project],
  which never contains a model subgroup).
* **Per-molecule composite input-provenance hash (staleness).** PRD §5.1 requires each
  model be stamped with a per-molecule hash of "the inputs the corrected-FRET was
  computed from". [`input_provenance_hash`][] folds the input-trace identity
  ([`input_trace_hash`][] over the windowed intensity), the analysis-window bounds,
  and the molecule's *effective applied* α and γ (apparent-E toggle folded in). If a
  re-extraction, a window edit, or a **correction change** alters any of these, the
  recomputed hash diverges and [`stale_molecule_keys`][] flags the model stale
  ([`live_molecule_keys`][] is its complement, the set TDP/dwell analysis keeps).
  The re-flag scope is **per-factor** because each molecule's *own* stored factors are
  read: a γ-median shift re-stales only the fallback molecules, while a global-α
  recalibration re-stales the whole cohort. [`reidealize`][] re-fits a stale model
  over the current inputs. See PRD §5.1 and ADR-0029.

**Auto state-count.** With ``nstates=None`` the fit is repeated over ``nstates_grid``
and the model with the largest ELBO (the variational evidence lower bound) is kept —
the standard, statistically-consistent state-count selection for VB-HMM idealization
of smFRET traces [Bronson2009] (max-evidence beats max-likelihood; ELBO-maximization
carries theoretical guarantees [CheriefAbdellatif2018]). Pass an explicit ``nstates``
to fix it (a per-trace manual override the GUI exposes).

At the MVP the idealization input is the **background-subtracted** donor/acceptor
intensity (the ``corrected`` trace quantity = disk sum − local background; the M1
meaning — photophysical α/γ corrections are M3), so the states are apparent-E states
consistent with [`tether.fret.apparent_fret`][].

References
----------
[Bronson2009] Bronson, Fei, Hofman, Gonzalez & Wiggins. "Learning rates and states
    from biophysical time series: a Bayesian approach to model selection and
    single-molecule FRET data." Biophysical Journal (2009) — vbFRET; max-evidence
    (ELBO) model selection of the number of states.
[CheriefAbdellatif2018] Chérief-Abdellatif. "Consistency of ELBO maximization for
    model selection." (2018) — theoretical guarantees for ELBO-based selection.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from shutil import copy2, rmtree
from tempfile import mkdtemp, mkstemp
from typing import TYPE_CHECKING, Any

import numpy as np

from tether.idealize.driver import (
    DEFAULT_SIDECAR_TIMEOUT,
    IdealizationResult,
    path_by_frame,
    run_vbfret,
    states_from_idealized,
)
from tether.idealize.smd import DEFAULT_GROUP, write_smd
from tether.idealize_choices import IDEALIZE_METHODS
from tether.imaging.extract import read_molecules, read_traces
from tether.project._guarded_publish import _replace_project
from tether.project.correct import METHOD_APPARENT_TOGGLE, METHOD_APPARENT_UNAVAILABLE
from tether.project.trace_layers import INTENSITY_QUANTITY_LAYERS

if TYPE_CHECKING:
    from os import PathLike

    from tether.project.core import Project

__all__ = [
    "IDEALIZATION_GROUP",
    "IDEALIZE_METHODS",
    "MODEL_TYPE_DEFAULT",
    "MODEL_TYPE_EBHMM",
    "NSTATES_GRID_DEFAULT",
    "FitCondition",
    "ModelOrigin",
    "ModelStates",
    "RefitMembers",
    "RefitMembersMoved",
    "StalenessStamp",
    "StoredIdealization",
    "idealize_molecules",
    "input_provenance_hash",
    "input_trace_hash",
    "list_idealizations",
    "live_molecule_keys",
    "read_idealization",
    "read_model_origins",
    "read_model_states",
    "read_staleness_stamp",
    "refit_membership",
    "reidealize",
    "stale_molecule_keys",
    "stale_row_ids",
    "stale_row_ids_each",
    "write_idealization_model",
]

#: The frozen §5 container group model subgroups are written under.
IDEALIZATION_GROUP = "idealization"
#: Suffix of the transient subgroup a model is staged in before the atomic swap.
_WRITING_SUFFIX = ".__writing__"
#: Default idealization method (the consensus VB-HMM behind the M0.5 parity target).
MODEL_TYPE_DEFAULT = "vbconhmm"
#: ebFRET empirical-Bayes population HMM [vandeMeent2014] — the second global
#: idealizer the M6 suite offers (a ``model_type`` value for `idealize_molecules`).
MODEL_TYPE_EBHMM = "ebhmm"
#: State counts swept for auto (max-ELBO) model selection when ``nstates`` is None
#: (PRD §11.2 idealization tunable; the vbFRET-family model-selection range).
NSTATES_GRID_DEFAULT: tuple[int, ...] = (1, 2, 3, 4)

#: The ``/traces`` channel/quantity the fit consumes, by ``intensity_quantity`` key
#: (the canonical mapping — ``corrected`` = background-subtracted disk intensity, the
#: apparent-E input at M2).
_QUANTITY_KEYS = INTENSITY_QUANTITY_LAYERS

#: Canonical model attrs `write_idealization_model` owns; a caller's ``extra_attrs``
#: may not override them (else return-leg provenance could clobber ``type``/``nstates``/…).
_RESERVED_MODEL_ATTRS = frozenset(
    {
        "type",
        "nstates",
        "dtype",
        "intensity_quantity",
        "nstates_selected_by",
        "n_molecules",
        "app_version",
        "created_utc",
        "elbo",
        "elbo_by_nstates",
        "condition_id",
        "condition_label",
    }
)


@dataclass(frozen=True)
class FitCondition:
    """The one condition that a model was fitted for, as it was at the fit (#2222).

    ``condition_id`` changes when a person corrects the condition, and ``label`` is the
    readable label of [`tether.project.conditions.condition_labels`][] at the fit. A model
    keeps both as they were.
    """

    condition_id: str
    label: str


@dataclass(frozen=True)
class StoredIdealization:
    """One idealization model persisted under ``/idealization/{model_name}``.

    ``idealized`` is ``(n_molecules, n_frames)`` float FRET level (NaN outside each
    molecule's analysis window); ``state_paths`` is the matching int64 state index
    ([`tether.idealize.NO_STATE`][] outside the window). Where the file holds a path of
    another shape, any use of it raises `ValueError` with the reason (#2133). Row ``i`` of every
    per-molecule array corresponds to ``molecule_keys[i]`` / ``molecule_ids[i]`` /
    ``input_hashes[i]``. ``molecule_ids`` is the **unique** per-row identity (the
    ``molecule_key`` is *not* unique — §7.10 quantized-coordinate collisions), so it
    is the correct staleness join key.
    """

    model_name: str
    model_type: str
    nstates: int
    means: np.ndarray
    variances: np.ndarray | None
    tmatrix: np.ndarray | None
    norm_tmatrix: np.ndarray | None
    elbo: float | None
    # ``None`` only when read back from a model that carries no idealized dataset;
    # idealize_molecules always writes one (it refuses a degenerate fit).
    idealized: np.ndarray | None
    state_paths: np.ndarray
    molecule_keys: list[str]
    molecule_ids: list[str]
    input_hashes: list[str]
    intensity_quantity: str
    nstates_selected_by: str  # "max-elbo" | "fixed"
    elbo_by_nstates: dict[int, float] | None
    app_version: str
    created_utc: str
    # Appendix-D.2 population-model members (PRD §10): the N×N transition-rate
    # matrix, the unnormalized initial-state Dirichlet posterior ``pi`` (divide by
    # its sum for the initial-state probability vector), the normalized state
    # populations ``frac``, and the variational prior hyperparameters (the
    # ``priors/`` subgroup). ``None`` for a model type that produces none
    # (threshold/k-means) or a legacy model written before M6.
    rates: np.ndarray | None = None
    pi: np.ndarray | None = None
    frac: np.ndarray | None = None
    priors: dict[str, np.ndarray] | None = None
    #: The one condition the model was fitted for (#2222). ``None`` for a fit of the whole
    #: project or of several conditions, an imported model and a model older than #2222.
    condition: FitCondition | None = None

    @property
    def n_molecules(self) -> int:
        """Number of per-molecule rows in this model (one per fitted molecule)."""
        return len(self.molecule_keys)


@dataclass(frozen=True)
class StalenessStamp:
    """The three fields of a stored model that [`stale_row_ids`][] reads (#1079).

    [`read_staleness_stamp`][] returns it without the ``(n_molecules, n_frames)``
    ``idealized`` and ``state_path`` arrays that [`read_idealization`][] loads.
    """

    molecule_ids: list[str]
    input_hashes: list[str]
    intensity_quantity: str


@dataclass(frozen=True)
class ModelStates:
    """The state count and the state means of a stored model (#2064).

    [`read_model_states`][] returns it without the ``(n_molecules, n_frames)``
    ``idealized`` and ``state_path`` arrays that [`read_idealization`][] loads.
    ``means`` is ``None`` for a model that stores no ``mean``.
    """

    nstates: int
    means: np.ndarray | None


@dataclass(frozen=True)
class ModelOrigin:
    """Which fit made a stored model: its method, its condition, and whether it was imported."""

    model_type: str
    condition: FitCondition | None
    imported: bool


def input_trace_hash(donor: np.ndarray, acceptor: np.ndarray, quantity: str) -> str:
    """SHA-256 of one molecule's exact idealization input over its analysis window.

    ``donor``/``acceptor`` are the *windowed* 1-D intensity slices actually fed to
    the fit (already trimmed to ``[pre, post)``). The quantity name is folded in so
    the same numbers read from a different trace layer hash differently. Inputs are
    cast to C-contiguous ``float64`` first, so the digest is stable regardless of the
    on-disk float width (``/traces`` is ``float32``). This is the **input-trace
    identity** component of the composite staleness stamp ([`input_provenance_hash`][],
    PRD §5.1): a re-extraction that changes the trace changes the hash.
    """
    d = np.ascontiguousarray(np.asarray(donor, dtype="float64"))
    a = np.ascontiguousarray(np.asarray(acceptor, dtype="float64"))
    h = hashlib.sha256()
    h.update(f"{quantity}|{d.shape[0]}|".encode())
    h.update(d.tobytes())
    h.update(a.tobytes())
    return h.hexdigest()


#: ``correction_method`` values (and the ``""`` un-corrected extraction default) under
#: which no absolute γ-corrected E is formed, so the *effective applied* correction is
#: apparent E — leakage α = 0 and detection γ = 1 (`tether.fret.apparent_fret`).
_APPARENT_METHODS = frozenset({"", METHOD_APPARENT_TOGGLE, METHOD_APPARENT_UNAVAILABLE})


def _effective_factors(alpha: float, gamma: float, correction_method: str) -> tuple[float, float]:
    """The (α, γ) actually applied to form this molecule's E, given its method.

    Apparent-E methods (and the un-corrected ``""`` default) apply no photophysical
    correction, so their effective factors are the apparent-E identity ``(0.0, 1.0)``
    (§7.2, [`tether.fret.apparent_fret`][]); a ``corrected``/``manual`` molecule uses
    its stored ``/molecules.alpha`` / ``/molecules.gamma`` (PRD §5.1 "effective applied
    α and γ"). Folding the **effective** factor — not the raw stored one — means a
    change to a stored factor while a molecule stays on apparent E does not spuriously
    re-stale it (the corrected-E it would feed is never displayed).
    """
    if correction_method in _APPARENT_METHODS:
        return 0.0, 1.0
    return float(alpha), float(gamma)


def _canonical_float(value: float) -> str:
    """A platform-stable, exact string for a float folded into the provenance digest.

    ``float.hex`` for finite values (an exact IEEE-754 round-trip, byte-identical across
    the 3-OS CI matrix) and explicit tokens for the non-finite sentinels, so the digest
    never depends on a NaN bit pattern.
    """
    value = float(value)
    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "inf" if value > 0 else "-inf"
    return value.hex()


def input_provenance_hash(
    donor: np.ndarray,
    acceptor: np.ndarray,
    *,
    quantity: str,
    alpha: float,
    gamma: float,
    correction_method: str,
    pre: int,
    post: int,
) -> str:
    """Composite per-molecule staleness stamp (PRD §5.1 ``/idealization``).

    The idealization's per-molecule provenance hash of **the inputs the corrected-FRET
    was computed from**: the input-trace identity ([`input_trace_hash`][] over the
    windowed intensity), the analysis-window bounds, and the molecule's *effective
    applied* leakage α and detection γ — with the apparent-E toggle folded in through
    `_effective_factors` (apparent E hashes as ``α=0, γ=1``). Deliberately **not**
    a hash of the final E array (which would miss a window-only edit that rounds to the
    same E) and **not** the global factor set (which would falsely STALE the whole
    cohort on any unrelated global-median shift).

    The **per-factor re-flag scope** of §5.1 falls out of reading each molecule's *own*
    stored factors: γ carries a per-molecule value with a population-median fallback, so
    a γ-median shift changes only the fallback molecules' ``/molecules.gamma`` (only they
    re-stale), whereas applied α is purely global — an α recalibration changes every
    molecule's ``/molecules.alpha`` (the whole cohort re-stales: the intended
    condition-wide re-idealization event). See ADR-0029.
    """
    eff_alpha, eff_gamma = _effective_factors(alpha, gamma, correction_method)
    h = hashlib.sha256()
    h.update(b"tether-idealization-provenance-v2\n")
    h.update(input_trace_hash(donor, acceptor, quantity).encode())
    h.update(f"|window={int(pre)},{int(post)}".encode())
    h.update(f"|alpha={_canonical_float(eff_alpha)}".encode())
    h.update(f"|gamma={_canonical_float(eff_gamma)}".encode())
    return h.hexdigest()


def _resolve_quantity(quantity: str) -> tuple[str, str]:
    try:
        return _QUANTITY_KEYS[quantity]
    except KeyError:
        raise ValueError(
            f"intensity_quantity must be one of {sorted(_QUANTITY_KEYS)}, got {quantity!r}"
        ) from None


def _to_str(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _select_rows(
    molecules: np.ndarray,
    molecule_keys: list[str] | None,
    *,
    include_rejected: bool,
) -> list[int]:
    """Row indices (store order) of the molecules to idealize.

    ``None`` selects every extracted molecule. A requested key absent from
    ``/molecules`` is an error (never a silent drop). A key that maps to multiple
    rows (the §7.10 duplicate-``molecule_key`` case) selects all of them, preserving
    store order. Rejected rows are excluded unless explicitly included (PRD §7.5).
    """
    keys = [_to_str(k) for k in molecules["molecule_key"]]
    if molecule_keys is None:
        rows = list(range(len(keys)))
    else:
        wanted = list(dict.fromkeys(molecule_keys))  # de-dup, keep caller order
        by_key: dict[str, list[int]] = {}
        for i, k in enumerate(keys):
            by_key.setdefault(k, []).append(i)
        missing = [k for k in wanted if k not in by_key]
        if missing:
            raise KeyError(f"no molecule with molecule_key(s) {missing} in the store")
        rows = []
        for k in wanted:
            rows.extend(by_key[k])
    return _without_rejected(molecules, rows, include_rejected)


def _rows_by_id(
    molecules: np.ndarray, molecule_ids: Sequence[str], *, include_rejected: bool
) -> list[int]:
    """Row indices (caller's order) of exactly the rows whose ``molecule_id`` is listed.

    Unlike a ``molecule_key``, the ``molecule_id`` is unique per row (§7.10), so a row
    that shares a key with a listed one is not pulled in (#2221). A listed id absent from
    ``/molecules`` is an error, as a missing key is in ``_select_rows``, and so is an id
    listed twice. Rejected rows are excluded unless explicitly included, as there.
    """
    wanted = list(molecule_ids)
    repeated = sorted({mid for mid, n in Counter(wanted).items() if n > 1})
    if repeated:
        raise ValueError(f"molecule_ids lists {repeated} more than once")
    row_by_id = {_to_str(mid): row for row, mid in enumerate(molecules["molecule_id"])}
    missing = [mid for mid in wanted if mid not in row_by_id]
    if missing:
        raise KeyError(f"no molecule with molecule_id(s) {missing} in the store")
    return _without_rejected(molecules, [row_by_id[mid] for mid in wanted], include_rejected)


def _without_rejected(molecules: np.ndarray, rows: list[int], include_rejected: bool) -> list[int]:
    """``rows`` without the rejected ones, unless ``include_rejected`` (PRD §7.5)."""
    if include_rejected:
        return rows
    from tether.project.labels import CurationLabel

    labels = molecules["curation_label"]
    return [row for row in rows if int(labels[row]) != int(CurationLabel.REJECT)]


def _require_chosen_molecules(smd_path: Path, chosen: list[str]) -> None:
    """Refuse a fit whose input holds other molecules than ``chosen``, row for row (#2221).

    The sidecar fits the rows of the SMD, so its ``molecule_id`` values, read back after the
    fit, are the molecules of the model. Called before anything is written to the project.
    Only the ids are read, so a large project needs no second copy of its traces here.
    """
    import h5py

    with h5py.File(smd_path, "r") as f:
        stored = f.get(f"{DEFAULT_GROUP}/tether/molecule_id")
        fitted = [] if stored is None else [_to_str(x) for x in stored[()]]
    if fitted != chosen:
        others = len(set(fitted).symmetric_difference(chosen))
        raise ValueError(
            f"the fit does not hold the {len(chosen)} molecules that were chosen "
            f"({others} differ, or their order does); nothing was saved"
        )


def _windows(molecules: np.ndarray, rows: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """Per-selected-molecule analysis window ``(pre, post)`` (SMD half-open bounds).

    Uses the editable ``analysis_window`` (defaults to the native ``frame_range`` at
    extraction) so the fit idealizes exactly the frames the curator kept. Falls back
    to ``frame_range`` for a row whose window was never set (a zero ``[0, 0]``).
    """
    aw = molecules["analysis_window"]
    fr = molecules["frame_range"]
    pre = np.empty(len(rows), dtype="int64")
    post = np.empty(len(rows), dtype="int64")
    for j, i in enumerate(rows):
        lo, hi = int(aw[i][0]), int(aw[i][1])
        if hi <= lo:  # window unset -> the molecule's native extent
            lo, hi = int(fr[i][0]), int(fr[i][1])
        pre[j], post[j] = lo, hi
    return pre, post


def _select_by_elbo(
    smd_path: Path,
    *,
    nstates_grid: tuple[int, ...],
    runner: Callable[..., IdealizationResult],
    run_kwargs: dict,
) -> tuple[IdealizationResult, int, dict[int, float]]:
    """Fit at each ``nstates`` in the grid and keep the max-ELBO model [Bronson2009].

    Returns ``(winning_result, chosen_nstates, elbo_by_nstates)``. A fit whose model
    reports a **non-finite** ELBO (``None``, ``NaN`` or ``inf`` — a degenerate/failed
    fit) is scored ``-inf`` so it never wins over a comparable finite fit; a raw NaN
    must never reach `max` (NaN comparisons are always ``False``, which would
    make the winner order-dependent and could select the degenerate model). Ties in
    ELBO break toward the **smallest** state count (parsimony), so an all-``-inf``
    grid deterministically keeps the simplest model.
    """
    if not nstates_grid:
        raise ValueError("nstates_grid must be non-empty for auto state-count selection")
    results: dict[int, IdealizationResult] = {}
    elbo_by_nstates: dict[int, float] = {}
    for k in nstates_grid:
        res = runner(smd_path, nstates=int(k), **run_kwargs)
        results[int(k)] = res
        elbo = res.model.elbo
        elbo_by_nstates[int(k)] = (
            float(elbo) if elbo is not None and np.isfinite(elbo) else float("-inf")
        )
    # Highest ELBO wins; ties (incl. an all--inf grid) break toward the smallest k.
    chosen = max(elbo_by_nstates, key=lambda k: (elbo_by_nstates[k], -k))
    return results[chosen], chosen, elbo_by_nstates


def idealize_molecules(
    project: Project | str | PathLike[str],
    molecule_keys: list[str] | None = None,
    *,
    molecule_ids: Sequence[str] | None = None,
    model_type: str = MODEL_TYPE_DEFAULT,
    nstates: int | None = None,
    nstates_grid: tuple[int, ...] = NSTATES_GRID_DEFAULT,
    model_name: str | None = None,
    intensity_quantity: str = "corrected",
    sidecar_python: str | PathLike[str] | None = None,
    nrestarts: int | None = None,
    scratch_dir: str | PathLike[str] | None = None,
    timeout: float | None = DEFAULT_SIDECAR_TIMEOUT,
    overwrite: bool = False,
    include_rejected: bool = False,
    require_held_lock: bool = False,
    write_guard: Callable[[], None] | None = None,
    seed: int | None = None,
    condition: FitCondition | None = None,
    _runner: Callable[..., IdealizationResult] = run_vbfret,
) -> StoredIdealization:
    """Idealize selected molecules and write ``/idealization/{model_name}``.

    Parameters
    ----------
    project:
        A [`Project`][tether.project.core.Project] or a path to a ``.tether`` store.
    molecule_keys:
        The molecules to idealize (``None`` = every eligible extracted molecule).
        Rejected rows are omitted unless ``include_rejected=True``. Order is store
        order; a duplicate ``molecule_key`` (§7.10) idealizes each matching row, also
        one of another condition or label. To fit exact rows, give ``molecule_ids``.
    molecule_ids:
        The molecules to idealize by their unique ``molecule_id``, in the order given
        (#2221). Each id names one row, so no other row that shares its ``molecule_key``
        is fitted. Rejected rows are omitted unless ``include_rejected=True``. Give keys or
        ids, not both.
    model_type:
        A sidecar model key (default ``"vbconhmm"``; see
        [`tether.idealize.run_vbfret`][]). A per-trace key (``"vbfret"`` or
        ``"mlhmm"``) is refused: ``/idealization`` keeps one set of state means per
        model. Fit it with [`tether.idealize.run_vbfret`][] instead.
    nstates:
        Fixed state count. ``None`` (default) selects it by maximum ELBO over
        ``nstates_grid`` [Bronson2009].
    nstates_grid:
        State counts swept when ``nstates is None``.
    model_name:
        Subgroup name under ``/idealization`` (default: ``model_type``). Refuses to
        clobber an existing model unless ``overwrite=True``.
    intensity_quantity:
        Which ``/traces`` layer feeds the fit: ``"corrected"`` (default,
        background-subtracted — the apparent-E input) or ``"raw"``.
    sidecar_python, nrestarts, timeout:
        Forwarded to [`tether.idealize.run_vbfret`][].
    scratch_dir:
        Where the transient SMD + per-fit model files are written. Handled
        **locally** (not forwarded to ``run_vbfret``); ``None`` (default) uses a
        temporary directory removed on exit.
    overwrite:
        Replace an existing ``/idealization/{model_name}``.
    include_rejected:
        Include molecules carrying the sticky reject label. ``False`` by default,
        matching the product contract; callers must opt in explicitly.
    require_held_lock:
        Require the supplied [`Project`][] handle's exact held sidecar nonce
        before fitting and again immediately before persistence. The GUI session
        enables this stricter retained-ownership contract; headless callers keep
        the normal unlocked-or-self-owned writer check by default.
    write_guard:
        Optional ownership check invoked at the canonical persistence boundary,
        after sidecar fitting and immediately before the HDF5 model write/swap.
        Owning orchestrators use it to fail closed if a long fit outlives its lock.
        Supplied by the caller; ``require_held_lock`` instead derives that check
        from this handle's own retained nonce. When both are given they compose --
        the derived nonce check runs first, then this callback.
    seed:
        Forwarded to [`tether.idealize.run_vbfret`][] for every fit, so the same inputs,
        settings and seed give the same model on the same build (ADR-0075). ``None``
        (default) keeps tMAVEN's own unseeded behaviour. The seed is not stored in the
        model.
    condition:
        The one condition the molecules were chosen from, which the model records (#2222).
        It selects nothing. ``None`` (default) records no condition.

    Returns
    -------
    StoredIdealization
        The persisted model (also readable back via [`read_idealization`][]).

    Raises
    ------
    ValueError
        Empty selection, ``molecule_keys`` and ``molecule_ids`` together, an id listed
        twice, unknown ``intensity_quantity``, a store without the requested trace layer,
        a fit that does not hold the chosen molecules (nothing is written), a per-trace
        ``model_type`` (``"vbfret"`` or ``"mlhmm"``, refused before any fit), a
        ``model_type`` that ends in a threshold, or that has no ELBO when ``nstates`` is
        ``None`` (both refused before any fit), or a fitted model with no finite state mean.
    KeyError
        A requested ``molecule_key`` or ``molecule_id`` absent from ``/molecules``.
    FileExistsError
        ``/idealization/{model_name}`` exists and ``overwrite`` is False.
    tether.project.lock.LockedError
        A foreign writer owns the project before fitting or takes ownership
        before the fitted model is persisted.
    """
    from tether.project.core import Project as _Project

    if model_type in PER_TRACE_MODEL_TYPES:
        # Refused before the store is opened or a fit is spent (issue #545, ADR-0110, ADR-0185).
        fit = "vbFRET" if model_type == "vbfret" else "maximum-likelihood HMM"
        raise ValueError(
            f"model_type={model_type!r} is a per-trace {fit}: each trace has its own states, "
            "and /idealization stores one shared set of state means, so the project cannot "
            "store it yet. Fit it with tether.idealize.run_vbfret instead."
        )
    _require_state_count(model_type, nstates)
    if molecule_keys is not None and molecule_ids is not None:
        raise ValueError("select the molecules by molecule_keys or by molecule_ids, not by both")

    proj = project if isinstance(project, _Project) else _Project.open(project)
    path = proj.path
    # This public function is also called directly (not only through
    # Project.idealize), so establish the canonical writer check here too.
    if require_held_lock:
        start_nonce = proj._assert_held_lock()

        def writer_guard() -> None:
            proj._assert_held_lock(expected_nonce=start_nonce)

    else:
        writer_guard = proj._assert_writable
        writer_guard()
    donor_key, acceptor_key = _resolve_quantity(intensity_quantity)
    model_name = model_name or model_type

    molecules = read_molecules(path)
    if molecules.shape[0] == 0:
        raise ValueError(f"{path.name} has no extracted molecules to idealize")
    traces = read_traces(path)
    for key in (donor_key, acceptor_key):
        if key not in traces:
            raise ValueError(
                f"{path.name}/traces has no {key!r} layer "
                f"(intensity_quantity={intensity_quantity!r})"
            )

    if molecule_ids is not None:
        rows = _rows_by_id(molecules, molecule_ids, include_rejected=include_rejected)
    else:
        rows = _select_rows(molecules, molecule_keys, include_rejected=include_rejected)
    if not rows:
        raise ValueError("no molecules selected to idealize")
    _refuse_existing(path, model_name, overwrite)

    # Slice the selected rows first, then cast the subset — avoids casting the whole
    # (N, max_T) trace array to float64 when only a few molecules are idealized.
    donor = np.asarray(traces[donor_key][rows], dtype="float64")
    acceptor = np.asarray(traces[acceptor_key][rows], dtype="float64")
    pre, post = _windows(molecules, rows)
    sel_keys = [_to_str(molecules["molecule_key"][i]) for i in rows]
    sel_ids = [_to_str(molecules["molecule_id"][i]) for i in rows]

    # Per-molecule composite input-provenance hash: the windowed input identity + the
    # analysis-window bounds + the molecule's effective applied α/γ (apparent-E toggle
    # folded in). A later correction change re-stales the dependent idealization with
    # per-factor scope (§5.1; ADR-0029).
    alpha_col = molecules["alpha"]
    gamma_col = molecules["gamma"]
    method_col = molecules["correction_method"]
    input_hashes = [
        input_provenance_hash(
            donor[j, pre[j] : post[j]],
            acceptor[j, pre[j] : post[j]],
            quantity=intensity_quantity,
            alpha=float(alpha_col[rows[j]]),
            gamma=float(gamma_col[rows[j]]),
            correction_method=_to_str(method_col[rows[j]]),
            pre=int(pre[j]),
            post=int(post[j]),
        )
        for j in range(len(rows))
    ]

    raw = np.stack([donor, acceptor], axis=-1)  # (n_sel, n_frames, 2)
    # The SMD + per-fit model files are transient. Default to a temp dir cleaned on
    # exit so nothing is left beside the user's project (auto mode writes one model
    # file per grid entry); an explicit scratch_dir is the caller's to own/keep.
    owns_scratch = scratch_dir is None
    scratch = (
        Path(scratch_dir) if scratch_dir is not None else Path(mkdtemp(prefix="tether-idealize-"))
    )
    try:
        scratch.mkdir(parents=True, exist_ok=True)
        # Not the names themselves: a model name can be longer than a file name can be, and can
        # hold a character that Windows does not allow in one.
        tag = hashlib.sha256(f"{path.stem}/{model_name}".encode()).hexdigest()[:16]
        smd_path = scratch / f"{tag}.idealize-in.hdf5"
        write_smd(
            smd_path,
            raw,
            source_names=[path.name],
            pre_list=pre,
            post_list=post,
            molecule_keys=sel_keys,
            molecule_ids=sel_ids,
            overwrite=True,
        )

        run_kwargs = {
            "model_type": model_type,
            "sidecar_python": sidecar_python,
            "nrestarts": nrestarts,
            "timeout": timeout,
        }
        if seed is not None:
            # Only when given, so a runner that predates the seed keeps working.
            run_kwargs["seed"] = seed
        if nstates is None:
            result, chosen_nstates, elbo_by_nstates = _select_by_elbo(
                smd_path,
                nstates_grid=tuple(int(k) for k in nstates_grid),
                runner=_runner,
                run_kwargs=run_kwargs,
            )
            selected_by = "max-elbo"
        else:
            result = _runner(smd_path, nstates=int(nstates), **run_kwargs)
            chosen_nstates = int(nstates)
            elbo_by_nstates = None
            selected_by = "fixed"

        _require_chosen_molecules(smd_path, sel_ids)
        # The sidecar fit may run for many minutes. Ownership can change while it
        # is outside the process, so re-check immediately before opening HDF5 r+.
        writer_guard()
        persist_guard = write_guard
        if write_guard is not None:
            caller_guard = write_guard

            def persist_guard() -> None:
                # A caller's guard turns on the staged write, which takes time of its
                # own: the writer check must hold at each of its boundaries too, or a
                # successor's save during staging is lost at the replace (#625).
                writer_guard()
                caller_guard()

        return _write_model(
            path,
            result=result,
            model_name=model_name,
            model_type=model_type,
            nstates=chosen_nstates,
            molecule_keys=sel_keys,
            molecule_ids=sel_ids,
            input_hashes=input_hashes,
            intensity_quantity=intensity_quantity,
            selected_by=selected_by,
            elbo_by_nstates=elbo_by_nstates,
            overwrite=overwrite,
            condition=condition,
            write_guard=persist_guard,
        )
    finally:
        if owns_scratch:
            rmtree(scratch, ignore_errors=True)


def _refuse_existing(path: Path, model_name: str, overwrite: bool) -> None:
    """Raise before any sidecar work if the model exists and overwrite is False."""
    import h5py

    _refuse_candidate_name(model_name)
    with h5py.File(path, "r") as f:
        exists = IDEALIZATION_GROUP in f and model_name in f[IDEALIZATION_GROUP]
    if exists and not overwrite:
        raise FileExistsError(
            f"/idealization/{model_name} already exists in {path.name} "
            "(pass overwrite=True to replace it)"
        )


def _refuse_candidate_name(model_name: str) -> None:
    """Raise ``ValueError`` for the name of a scan candidate, which no model can have (#939)."""
    from tether.project.scan_active import is_active_model_name

    if is_active_model_name(model_name):
        raise ValueError(
            f"{model_name!r} names a candidate of a model scan, and a candidate is never "
            "fitted again in its place; run the scan again"
        )


#: Sidecar model keys whose result has no shared states: each trace keeps its own
#: (``trace_level``), and the ensemble means are NaN. ``/idealization`` stores one set of
#: state means per model, so `idealize_molecules` refuses these keys (ADR-0110).
PER_TRACE_MODEL_TYPES = frozenset({"vbfret", "mlhmm"})


def _has_no_elbo(model_type: str) -> bool:
    """Whether the score of ``model_type`` is absent or a raw log-likelihood."""
    from tether.analysis.capabilities import model_family

    family = model_family(model_type)
    return family is not None and family.score in ("none", "log-likelihood")


def _require_state_count(model_type: str, nstates: int | None) -> None:
    """Refuse a fit whose stored number of states would be wrong (issue #936, ADR-0185)."""
    if model_type.startswith("threshold"):
        raise ValueError(
            f"model_type={model_type!r} always ends with two states, whatever nstates is, and "
            "/idealization stores one number of states, so the project cannot store it yet. Fit it "
            "with tether.idealize.run_vbfret instead."
        )
    if nstates is None and _has_no_elbo(model_type):
        raise ValueError(
            f"model_type={model_type!r} has no ELBO, so it cannot select a number of states: "
            "give nstates"
        )


def _idealized_and_paths(result: IdealizationResult) -> tuple[np.ndarray, np.ndarray]:
    """The ``(n_sel, n_frames)`` float idealized levels + int64 state paths.

    The SMD was built from exactly the selected molecules in order, so the model's
    ``idealized`` rows already align with the selection. A model **without** an
    ``idealized`` array (a degenerate/failed fit) is refused rather than persisted:
    writing it would leave a ``(0, 0)`` idealized/state_path beside length-``n_sel``
    key/id/hash datasets — a misaligned, useless model. Failing loud is safer.
    A model with no **finite** state mean (a per-trace model, whose states live in
    each trace's own ``trace_level`` entry) is refused for the same reason: mapping
    its rows to NaN means would put every frame in state 0 (ADR-0110).
    """
    idealized = result.model.idealized
    means = result.model.means
    if idealized is None or means.size == 0:
        raise ValueError(
            "idealization produced no state path (degenerate/failed fit): the model "
            "has no 'idealized' array; refusing to persist an empty model"
        )
    if not np.isfinite(np.asarray(means, dtype="float64")).any():
        raise ValueError(
            "the model has no finite state mean (a per-trace model keeps its states per "
            "trace); refusing to persist state paths that would all read state 0"
        )
    idealized = path_by_frame(
        np.asarray(idealized, dtype="float64"), "idealized", "the fitted model"
    )
    paths = states_from_idealized(idealized, means)
    return idealized, paths


def _fill_model_group(
    g: Any, model: StoredIdealization, dtype: str, extra_attrs: Mapping[str, object] | None
) -> None:
    """Write the attributes and datasets of one model into its new, empty group ``g``.

    The one place that knows the layout of a stored model (ADR-0024). A candidate of a model
    scan has the same layout in a group of its own (ADR-0181).
    """
    import h5py

    str_dt = h5py.string_dtype(encoding="utf-8")
    g.attrs["type"] = model.model_type
    g.attrs["nstates"] = int(model.nstates)
    g.attrs["dtype"] = dtype
    g.attrs["intensity_quantity"] = model.intensity_quantity
    g.attrs["nstates_selected_by"] = model.nstates_selected_by
    g.attrs["n_molecules"] = len(model.molecule_keys)
    g.attrs["app_version"] = model.app_version
    g.attrs["created_utc"] = model.created_utc
    if model.elbo is not None:
        g.attrs["elbo"] = model.elbo
    if model.elbo_by_nstates is not None:
        # Serialize a non-finite score (the -inf sentinel) as JSON null, so the
        # attr is always valid JSON; read_idealization maps null back to -inf.
        g.attrs["elbo_by_nstates"] = json.dumps(
            {str(k): (v if math.isfinite(v) else None) for k, v in model.elbo_by_nstates.items()}
        )
    if model.condition is not None:
        g.attrs["condition_id"] = model.condition.condition_id
        g.attrs["condition_label"] = model.condition.label
    for key, value in (extra_attrs or {}).items():
        g.attrs[key] = value

    g.create_dataset("mean", data=np.asarray(model.means, dtype="float64"))
    if model.variances is not None:
        g.create_dataset("var", data=np.asarray(model.variances, dtype="float64"))
    if model.tmatrix is not None:
        g.create_dataset("tmatrix", data=np.asarray(model.tmatrix, dtype="float64"))
    if model.norm_tmatrix is not None:
        g.create_dataset("norm_tmatrix", data=np.asarray(model.norm_tmatrix, dtype="float64"))
    # Appendix-D.2 population-model members (PRD §10). Written only when the fit
    # produced them; a threshold/k-means model has no rate matrix or priors.
    if model.rates is not None:
        g.create_dataset("rates", data=np.asarray(model.rates, dtype="float64"))
    if model.pi is not None:
        g.create_dataset("pi", data=np.asarray(model.pi, dtype="float64"))
    if model.frac is not None:
        g.create_dataset("frac", data=np.asarray(model.frac, dtype="float64"))
    if model.priors:
        pg = g.create_group("priors")
        for name, arr in model.priors.items():
            pg.create_dataset(name, data=np.asarray(arr, dtype="float64"))
    g.create_dataset(
        "idealized", data=np.asarray(model.idealized, dtype="float64"), compression="gzip"
    )
    g.create_dataset(
        "state_path", data=np.asarray(model.state_paths, dtype="int64"), compression="gzip"
    )
    g.create_dataset("molecule_key", data=list(model.molecule_keys), dtype=str_dt)
    g.create_dataset("molecule_id", data=list(model.molecule_ids), dtype=str_dt)
    g.create_dataset("input_hash", data=list(model.input_hashes), dtype=str_dt)


def _mark_results_of_replaced_fit(
    path: Path,
    model: StoredIdealization,
    overwrite: bool,
    write_guard: Callable[[], None] | None,
) -> None:
    """Mark stale each result snapshot in ``path`` that drew another fit named as ``model``.

    ``model`` is about to be written there. The mark is that of edge 25 of ADR-0103 (#2323). A
    snapshot that drew a fit with the same identity gets none, and neither does a write that
    is refused because the name is taken.
    """
    import h5py

    from tether.project.jobs import mark_stale_in
    from tether.project.snapshots import fit_identity

    if not overwrite:
        with h5py.File(path, "r") as f:
            if IDEALIZATION_GROUP in f and model.model_name in f[IDEALIZATION_GROUP]:
                return
    _inputs, identity = fit_identity(
        model_type=model.model_type,
        nstates=model.nstates,
        selected_by=model.nstates_selected_by,
        intensity_quantity=model.intensity_quantity,
        molecule_ids=model.molecule_ids,
        input_hashes=model.input_hashes,
    )
    mark_stale_in(path, "fit", model.model_name, identity, write_guard=write_guard)


def write_idealization_model(
    path: Path,
    *,
    model_name: str,
    model_type: str,
    nstates: int,
    dtype: str,
    means: np.ndarray,
    variances: np.ndarray | None,
    tmatrix: np.ndarray | None,
    norm_tmatrix: np.ndarray | None,
    elbo: float | None,
    idealized: np.ndarray,
    state_paths: np.ndarray,
    molecule_keys: list[str],
    molecule_ids: list[str],
    input_hashes: list[str],
    intensity_quantity: str,
    selected_by: str,
    elbo_by_nstates: dict[int, float] | None,
    app_version: str,
    created_utc: str,
    overwrite: bool,
    rates: np.ndarray | None = None,
    pi: np.ndarray | None = None,
    frac: np.ndarray | None = None,
    priors: dict[str, np.ndarray] | None = None,
    condition: FitCondition | None = None,
    extra_attrs: dict[str, object] | None = None,
    write_guard: Callable[[], None] | None = None,
) -> None:
    """Persist one ``/idealization/{model_name}`` subgroup as additive data.

    The **single writer** of the ``/idealization`` model layout, shared by the
    in-app fitter ([`idealize_molecules`][], ``selected_by`` ``"max-elbo"``/
    ``"fixed"``) and the tMAVEN return-leg importer
    ([`tether.project.handoff.apply_reconcile`][], ``selected_by="imported"``) so
    both stamp the exact same datasets/attrs against the M0-frozen ``/idealization``
    container group — a subgroup here is per-record data, never a structural change,
    so ``schema-guard`` stays green (ADR-0024, ADR-0025). The optional population-model
    members ``rates``/``pi``/``frac`` and the ``priors/`` subgroup (Appendix D.2, PRD
    §10) are written when the fit produced them (ADR-0041); they are per-record data
    too, so the freeze is unaffected.

    The model is staged in a transient ``{model_name}.__writing__`` subgroup and only
    then swapped in (delete the old entry, rename the staged one). A crash **before**
    the swap leaves the prior model intact plus a leftover ``.__writing__`` group that
    [`list_idealizations`][] ignores and the next write cleans up. The swap itself is
    delete-then-rename and is **not fully atomic**: a crash in the brief window between
    removing the old model and renaming the staged one can leave only the staged group
    (recoverable by re-running the write) — HDF5 has no atomic in-file rename-over, so
    this bounds the exposure rather than eliminating it. ``elbo`` must already be
    finite-guarded by the caller (``None`` for a non-finite/absent value; recorded as
    absent rather than as an out-of-range float attr). ``condition`` is the one condition the
    model was fitted for (#2222), stored as two attributes. ``extra_attrs`` carries any
    writer-specific provenance (e.g. the importer's source SMD/model paths + match
    counts) and **may not override a canonical attr** (`_RESERVED_MODEL_ATTRS`).

    Each result snapshot of this project that drew another fit with the name ``model_name``
    gets a stale mark (edge 25 of ADR-0103, #2323). With ``write_guard`` the mark and the model
    are published together, or not at all. Without it the mark is written first, so a crash
    can leave a mark with the old model, and never the new model without its mark.

    Raises ``ValueError`` if the row-aligned inputs (``molecule_ids`` / ``input_hashes``
    / ``idealized`` / ``state_paths``) disagree with ``molecule_keys`` in length, or if
    ``extra_attrs`` names a reserved attr — failing loud *before* any write rather than
    persisting partially-aligned or clobbered data. With ``write_guard`` supplied,
    the model is built in a same-directory sibling copy of the project, ownership is
    checked after staging, and the canonical file changes only through the final
    guarded ``os.replace``. Without a guard, the established in-file staging path is
    retained.

    That last check and the replace both run inside
    [`holding`][tether.project.lock.holding] on the record that ``<path>.lock`` carries,
    so a steal by another process that starts after the check waits until the replace has
    ended (#1862, ADR-0112). A corrupt record, or one that vanished before it was read,
    names no owner to hold: the guard still runs, and a guard that passes anyway is refused
    with [`LockError`][tether.project.lock.LockError]. A project with no ``<path>.lock``
    has no lock to hold, and publishes on the guard alone.

    A write with a guard holds the transition lock of the project from before the copy until
    the replace has ended, as ``guarded_project_write`` does (#2482). The store of a fit
    then loses no approval that another thread records beside it.
    """
    import h5py

    from tether.project.correction_states import _transition_lock

    _refuse_candidate_name(model_name)
    n = len(molecule_keys)
    idealized = np.asarray(idealized)
    state_paths = np.asarray(state_paths)
    row_counts = {
        "molecule_ids": len(molecule_ids),
        "input_hashes": len(input_hashes),
        "idealized": int(idealized.shape[0]) if idealized.ndim else 0,
        "state_path": int(state_paths.shape[0]) if state_paths.ndim else 0,
    }
    mismatched = {k: v for k, v in row_counts.items() if v != n}
    if mismatched:
        raise ValueError(
            f"row-aligned model inputs disagree with molecule_keys ({n}): {mismatched}; "
            "refusing to persist partially-aligned model data"
        )
    if extra_attrs:
        clashing = _RESERVED_MODEL_ATTRS & extra_attrs.keys()
        if clashing:
            raise ValueError(
                f"extra_attrs may not override canonical model attrs: {sorted(clashing)}"
            )

    stored = StoredIdealization(
        model_name=model_name,
        model_type=model_type,
        nstates=nstates,
        means=means,
        variances=variances,
        tmatrix=tmatrix,
        norm_tmatrix=norm_tmatrix,
        elbo=elbo,
        idealized=idealized,
        state_paths=state_paths,
        molecule_keys=molecule_keys,
        molecule_ids=molecule_ids,
        input_hashes=input_hashes,
        intensity_quantity=intensity_quantity,
        nstates_selected_by=selected_by,
        elbo_by_nstates=elbo_by_nstates,
        app_version=app_version,
        created_utc=created_utc,
        rates=rates,
        pi=pi,
        frac=frac,
        priors=priors,
        condition=condition,
    )
    canonical_path = Path(path)
    # No other thread writes under the transition lock between the copy and the replace (#2482).
    with nullcontext() if write_guard is None else _transition_lock(canonical_path):
        guarded_stage: Path | None = None
        write_path = canonical_path
        if write_guard is not None:
            write_guard()
            fd, raw_stage = mkstemp(
                prefix=f".{canonical_path.name}.",
                suffix=".idealization.tmp",
                dir=canonical_path.parent,
            )
            os.close(fd)
            guarded_stage = Path(raw_stage)
            try:
                copy2(canonical_path, guarded_stage)
                write_guard()
            except Exception:
                guarded_stage.unlink(missing_ok=True)
                raise
            write_path = guarded_stage

        try:
            if write_guard is not None:
                write_guard()
            # Before the model: a write in place that stops here leaves a mark too many (#2323).
            _mark_results_of_replaced_fit(write_path, stored, overwrite, write_guard)
            with h5py.File(write_path, "r+") as f:
                parent = f.require_group(IDEALIZATION_GROUP)
                if model_name in parent and not overwrite:  # re-checked under the write handle
                    raise FileExistsError(
                        f"/idealization/{model_name} already exists in {canonical_path.name}"
                    )
                staging = f"{model_name}{_WRITING_SUFFIX}"
                if staging in parent:
                    del parent[staging]  # clean up a prior aborted write
                g = parent.create_group(staging)
                _fill_model_group(g, stored, dtype, extra_attrs)

                # Swap inside the staging project. For a guarded write the canonical
                # project has not been opened or mutated by this process.
                if write_guard is not None:
                    write_guard()
                if model_name in parent:
                    del parent[model_name]
                parent.move(staging, model_name)

            if guarded_stage is not None:
                assert write_guard is not None
                # The last check and the replace run inside the lock's lifecycle guard (#1862).
                _replace_project(guarded_stage, canonical_path, write_guard)
                guarded_stage = None
        finally:
            if guarded_stage is not None:
                guarded_stage.unlink(missing_ok=True)


def _write_model(
    path: Path,
    *,
    result: IdealizationResult,
    model_name: str,
    model_type: str,
    nstates: int,
    molecule_keys: list[str],
    molecule_ids: list[str],
    input_hashes: list[str],
    intensity_quantity: str,
    selected_by: str,
    elbo_by_nstates: dict[int, float] | None,
    overwrite: bool,
    condition: FitCondition | None = None,
    write_guard: Callable[[], None] | None = None,
) -> StoredIdealization:
    """Write a fitted model subgroup (via [`write_idealization_model`][]) and
    return the in-memory [`StoredIdealization`][]."""
    model = result.model
    idealized, state_paths = _idealized_and_paths(result)
    created = datetime.now(UTC).isoformat()
    app_version = _app_version()
    # A non-finite ELBO (NaN/inf from a degenerate fit) is recorded as absent rather
    # than written as an out-of-range float attr / non-standard JSON (Infinity/NaN).
    elbo_val = float(model.elbo) if model.elbo is not None and math.isfinite(model.elbo) else None
    means = np.asarray(model.means, dtype="float64")
    variances = None if model.variances is None else np.asarray(model.variances, dtype="float64")
    tmatrix = None if model.tmatrix is None else np.asarray(model.tmatrix, dtype="float64")
    norm_tmatrix = (
        None if model.norm_tmatrix is None else np.asarray(model.norm_tmatrix, dtype="float64")
    )
    # Appendix-D.2 population-model members (PRD §10; carried whenever the fit
    # produced them — a consensus VB-HMM / ebFRET model does).
    rates = None if model.rates is None else np.asarray(model.rates, dtype="float64")
    pi = None if model.pi is None else np.asarray(model.pi, dtype="float64")
    frac = None if model.frac is None else np.asarray(model.frac, dtype="float64")
    priors = (
        None
        if model.priors is None
        else {k: np.asarray(v, dtype="float64") for k, v in model.priors.items()}
    )

    write_idealization_model(
        path,
        model_name=model_name,
        model_type=model_type,
        nstates=int(nstates),
        dtype=model.dtype,
        means=means,
        variances=variances,
        tmatrix=tmatrix,
        norm_tmatrix=norm_tmatrix,
        elbo=elbo_val,
        idealized=idealized,
        state_paths=state_paths,
        molecule_keys=molecule_keys,
        molecule_ids=molecule_ids,
        input_hashes=input_hashes,
        intensity_quantity=intensity_quantity,
        selected_by=selected_by,
        elbo_by_nstates=elbo_by_nstates,
        app_version=app_version,
        created_utc=created,
        overwrite=overwrite,
        rates=rates,
        pi=pi,
        frac=frac,
        priors=priors,
        condition=condition,
        write_guard=write_guard,
    )

    return StoredIdealization(
        model_name=model_name,
        model_type=model_type,
        nstates=int(nstates),
        means=means,
        variances=variances,
        tmatrix=tmatrix,
        norm_tmatrix=norm_tmatrix,
        elbo=elbo_val,
        idealized=idealized,
        state_paths=state_paths,
        molecule_keys=list(molecule_keys),
        molecule_ids=list(molecule_ids),
        input_hashes=list(input_hashes),
        intensity_quantity=intensity_quantity,
        nstates_selected_by=selected_by,
        elbo_by_nstates=elbo_by_nstates,
        app_version=app_version,
        created_utc=created,
        rates=rates,
        pi=pi,
        frac=frac,
        priors=priors,
        condition=condition,
    )


def _app_version() -> str:
    from tether import __version__

    return str(__version__)


def list_idealizations(project: Project | str | PathLike[str]) -> list[str]:
    """Names of the models written under ``/idealization`` (sorted)."""
    import h5py

    from tether.project.core import Project as _Project

    path = project.path if isinstance(project, _Project) else Path(project)
    with h5py.File(path, "r") as f:
        if IDEALIZATION_GROUP not in f:
            return []
        # Skip any transient staging group left by a crashed overwrite.
        return sorted(k for k in f[IDEALIZATION_GROUP] if not k.endswith(_WRITING_SUFFIX))


def read_model_origins(project: Project | str | PathLike[str]) -> dict[str, ModelOrigin]:
    """Return the [`ModelOrigin`][] of each model under ``/idealization`` (a read, #2222).

    Only attributes are read, so a project with large models costs no more.
    """
    import h5py

    from tether.project.core import Project as _Project

    path = project.path if isinstance(project, _Project) else Path(project)
    names = list_idealizations(path)
    with h5py.File(path, "r") as f:
        attrs = {name: f[IDEALIZATION_GROUP][name].attrs for name in names}
        return {
            name: ModelOrigin(
                _to_str(a.get("type", "")),
                _fit_condition(a),
                _to_str(a.get("nstates_selected_by", "")) == "imported",
            )
            for name, a in attrs.items()
        }


def _fit_condition(attrs: Any) -> FitCondition | None:
    """The condition a model records, or ``None``."""
    condition_id = _to_str(attrs.get("condition_id", ""))
    if not condition_id:
        return None
    return FitCondition(condition_id, _to_str(attrs.get("condition_label", "")))


def _model_group(f: Any, model_name: str, path: str | PathLike[str]) -> Any:
    """The open ``/idealization/{model_name}`` group, or ``KeyError`` if it is absent.

    ``scan_candidates/<name>`` is a candidate that is, or was, the active fit of a shared model
    (#939). One that was never selected is absent here.
    """
    from tether.project.scan_active import active_model_group, is_active_model_name

    if is_active_model_name(model_name):
        return active_model_group(f, model_name, path)
    if IDEALIZATION_GROUP not in f or model_name not in f[IDEALIZATION_GROUP]:
        raise KeyError(f"no /idealization/{model_name} in {Path(path).name}")
    return f[IDEALIZATION_GROUP][model_name]


def _read_stamp(g: Any) -> StalenessStamp:
    """The staleness fields of one open model group; both readers decode them here."""
    return StalenessStamp(
        molecule_ids=[_to_str(x) for x in g["molecule_id"][()]],
        input_hashes=[_to_str(h) for h in g["input_hash"][()]],
        intensity_quantity=_to_str(g.attrs.get("intensity_quantity", "corrected")),
    )


def read_staleness_stamp(project: Project | str | PathLike[str], model_name: str) -> StalenessStamp:
    """Read only what [`stale_row_ids`][] needs from ``/idealization/{model_name}``.

    The count of stale rows is the one a full [`read_idealization`][] gives, but the
    model's ``idealized`` and ``state_path`` datasets are not read (#1079). The stale
    check still reads the trace layers.
    """
    import h5py

    from tether.project.core import Project as _Project

    path = project.path if isinstance(project, _Project) else Path(project)
    with h5py.File(path, "r") as f:
        return _read_stamp(_model_group(f, model_name, path))


def read_model_states(project: Project | str | PathLike[str], model_name: str) -> ModelStates:
    """Read only the state count and the means of ``/idealization/{model_name}``.

    The values are those of a full [`read_idealization`][], but the model's per-molecule
    datasets are not read (#2064). Raise `KeyError` when the project has no such model.
    """
    import h5py

    from tether.project.core import Project as _Project

    path = project.path if isinstance(project, _Project) else Path(project)
    with h5py.File(path, "r") as f:
        g = _model_group(f, model_name, path)
        return ModelStates(
            nstates=int(g.attrs["nstates"]),
            means=np.asarray(g["mean"][()], dtype="float64") if "mean" in g else None,
        )


class _RefusedPath:
    """Stands in for a stored path of an unusable shape: any use raises the reason (#2133).

    The rest of the model still reads, so the application can list the model, tell whether
    it is stale and fit it again, while an analysis or a plot says what is wrong.
    """

    def __init__(self, reason: str) -> None:
        self._reason = reason

    def __array__(self, dtype: object = None, copy: object = None) -> np.ndarray:
        raise ValueError(self._reason)

    def __getitem__(self, index: object) -> np.ndarray:
        raise ValueError(self._reason)


def _read_path(g: Any, name: str, dtype: str, where: str) -> Any:
    """One stored path as ``(n_molecules, n_frames)``, or a `_RefusedPath`."""
    try:
        return path_by_frame(np.asarray(g[name][()], dtype=dtype), name, where)
    except ValueError as exc:
        return _RefusedPath(str(exc))


def read_idealization(
    project: Project | str | PathLike[str], model_name: str
) -> StoredIdealization:
    """Read ``/idealization/{model_name}`` back into a [`StoredIdealization`][].

    An ebFRET model saved before #2133 has an extra last axis of length 1 on its
    ``idealized`` and ``state_path``. It reads as ``(n_molecules, n_frames)``, and the
    file is not changed. A path with any other extra axis raises `ValueError` when it is
    used, and the rest of the model still reads.
    """
    import h5py

    from tether.project.core import Project as _Project

    path = project.path if isinstance(project, _Project) else Path(project)
    with h5py.File(path, "r") as f:
        g = _model_group(f, model_name, path)
        stored = _stored_model(g, model_name, f"{Path(path).name}, model {model_name!r}")
        if "project" not in g:
            return stored
        # An active fit can hold molecules of linked projects: keep the ones of this project.
        own = [i for i, ref in enumerate(g["project"][()]) if _to_str(ref) == "owner"]
        return replace(
            stored,
            idealized=None if stored.idealized is None else stored.idealized[own],
            state_paths=stored.state_paths[own],
            molecule_keys=[stored.molecule_keys[i] for i in own],
            molecule_ids=[stored.molecule_ids[i] for i in own],
            input_hashes=[stored.input_hashes[i] for i in own],
        )


def _stored_model(g: Any, model_name: str, where: str) -> StoredIdealization:
    """The model of one open group with the layout of `_fill_model_group`; ``where`` names it."""
    import h5py

    stamp = _read_stamp(g)

    def _opt(name: str) -> np.ndarray | None:
        return np.asarray(g[name][()], dtype="float64") if name in g else None

    elbo_json = g.attrs.get("elbo_by_nstates")
    elbo_by_nstates = (
        # A JSON null is the -inf sentinel a non-finite score was serialized as.
        {
            int(k): (float(v) if v is not None else float("-inf"))
            for k, v in json.loads(elbo_json).items()
        }
        if elbo_json is not None
        else None
    )
    # The Appendix-D.2 ``priors/`` subgroup (population-model hyperparameters):
    # every dataset in it, or None for a model that carries no priors.
    priors: dict[str, np.ndarray] | None = None
    if "priors" in g and isinstance(g["priors"], h5py.Group):
        pg = g["priors"]
        priors = {
            name: np.asarray(pg[name][()], dtype="float64")
            for name in pg
            if isinstance(pg[name], h5py.Dataset)
        } or None
    return StoredIdealization(
        model_name=model_name,
        model_type=_to_str(g.attrs.get("type", "")),
        nstates=int(g.attrs["nstates"]),
        means=_opt("mean"),
        variances=_opt("var"),
        tmatrix=_opt("tmatrix"),
        norm_tmatrix=_opt("norm_tmatrix"),
        elbo=float(g.attrs["elbo"]) if "elbo" in g.attrs else None,
        idealized=_read_path(g, "idealized", "float64", where) if "idealized" in g else None,
        state_paths=_read_path(g, "state_path", "int64", where),
        molecule_keys=[_to_str(k) for k in g["molecule_key"][()]],
        molecule_ids=stamp.molecule_ids,
        input_hashes=stamp.input_hashes,
        intensity_quantity=stamp.intensity_quantity,
        nstates_selected_by=_to_str(g.attrs.get("nstates_selected_by", "fixed")),
        elbo_by_nstates=elbo_by_nstates,
        app_version=_to_str(g.attrs.get("app_version", "")),
        created_utc=_to_str(g.attrs.get("created_utc", "")),
        rates=_opt("rates"),
        pi=_opt("pi"),
        frac=_opt("frac"),
        priors=priors,
        condition=_fit_condition(g.attrs),
    )


def stale_molecule_keys(project: Project | str | PathLike[str], model_name: str) -> list[str]:
    """Molecules whose current trace no longer matches the model's input hash.

    Recomputes each stored molecule's [`input_provenance_hash`][] from the *current*
    ``/traces`` + ``/molecules`` window and returns the ``molecule_key`` of every
    molecule whose recomputed hash diverges from the one recorded in
    ``/idealization/{model_name}`` — i.e. whose inputs changed since the fit (a
    re-extraction or a correction), so the idealization is stale for it (PRD §5
    staleness tracking). A molecule in the model but no longer in the store is
    reported as stale.

    The join is on the **unique** ``molecule_id`` (a per-row UUID), *not* the
    ``molecule_key`` — a ``molecule_key`` can name several rows (§7.10 quantized
    coordinate collisions), so joining on the key would recompute one row's hash for
    all its namesakes (spurious stale on one, a missed real change on another). Keys
    are returned de-duplicated in first-seen order.
    """
    return _stale_keys_for(project, read_idealization(project, model_name))


def _stale_keys_for(
    project: Project | str | PathLike[str], stored: StoredIdealization
) -> list[str]:
    """Staleness recompute for an **already-loaded** model (the shared body of
    [`stale_molecule_keys`][] and [`live_molecule_keys`][], so the model is read
    once). Returns the molecule keys of the rows [`stale_row_ids`][] reports,
    de-duplicated in first-seen order. An active fit (#939) is stale as a whole, by the
    rules of its scan candidate (ADR-0181).
    """
    from tether.project.core import Project as _Project
    from tether.project.scan_active import active_model_is_stale, is_active_model_name

    if is_active_model_name(stored.model_name):
        path = project.path if isinstance(project, _Project) else project
        stale_model = active_model_is_stale(path, stored.model_name)
        return list(dict.fromkeys(stored.molecule_keys)) if stale_model else []
    stale_ids = set(stale_row_ids(project, stored))
    stale: list[str] = []
    for key, mid in zip(stored.molecule_keys, stored.molecule_ids, strict=True):
        if mid in stale_ids and key not in stale:
            stale.append(key)
    return stale


def stale_row_ids(
    project: Project | str | PathLike[str], stored: StoredIdealization | StalenessStamp
) -> list[str]:
    """The ``molecule_id`` of every stale row of an already-loaded model, in model order.

    ``stored`` is a full model or only its [`StalenessStamp`][]; the result is the same.

    Recomputes each row's [`input_provenance_hash`][] from the current ``/traces`` +
    ``/molecules`` (a row absent from the store, or a vanished trace layer, is stale).
    Unlike the key list, this counts molecules: two stale rows that share a quantized
    ``molecule_key`` (§7.10) are two ids here and one key there.
    """
    return stale_row_ids_each(project, (stored,))[0]


def stale_row_ids_each(
    project: Project | str | PathLike[str],
    models: Sequence[StoredIdealization | StalenessStamp],
) -> list[list[str]]:
    """[`stale_row_ids`][] of each of ``models``, in the given order, from one store read (#1410).

    ``/molecules`` and ``/traces`` are read once however many models there are, so a
    caller that checks every model (the molecule list, #630) does not read the whole
    trace store once per model. Each model's list is exactly what [`stale_row_ids`][]
    returns for it; with no models the store is not read at all.
    """
    from tether.project.core import Project as _Project

    if not models:
        return []
    path = project.path if isinstance(project, _Project) else Path(project)
    molecules = read_molecules(path)
    traces = read_traces(path)
    return [_stale_rows(molecules, traces, stored) for stored in models]


def _stale_rows(
    molecules: np.ndarray,
    traces: dict[str, np.ndarray],
    stored: StoredIdealization | StalenessStamp,
) -> list[str]:
    """The stale ``molecule_id`` of one model against an already-read store (#1410)."""
    donor_key, acceptor_key = _resolve_quantity(stored.intensity_quantity)
    row_by_id = {_to_str(mid): i for i, mid in enumerate(molecules["molecule_id"])}
    donor_all = np.asarray(traces.get(donor_key), dtype="float64") if donor_key in traces else None
    acceptor_all = (
        np.asarray(traces.get(acceptor_key), dtype="float64") if acceptor_key in traces else None
    )
    pre_all = molecules["analysis_window"]
    fr_all = molecules["frame_range"]
    alpha_all = molecules["alpha"]
    gamma_all = molecules["gamma"]
    method_all = molecules["correction_method"]

    stale: list[str] = []
    for mid, recorded in zip(stored.molecule_ids, stored.input_hashes, strict=True):
        row = row_by_id.get(mid)
        if row is None or donor_all is None or acceptor_all is None:
            # the fitted row is gone from the store (or the trace layer vanished)
            stale.append(mid)
            continue
        lo, hi = int(pre_all[row][0]), int(pre_all[row][1])
        if hi <= lo:
            lo, hi = int(fr_all[row][0]), int(fr_all[row][1])
        current = input_provenance_hash(
            donor_all[row, lo:hi],
            acceptor_all[row, lo:hi],
            quantity=stored.intensity_quantity,
            alpha=float(alpha_all[row]),
            gamma=float(gamma_all[row]),
            correction_method=_to_str(method_all[row]),
            pre=lo,
            post=hi,
        )
        if current != recorded:
            stale.append(mid)
    return stale


class RefitMembersMoved(UserWarning):
    """A refit left out members of the stored model that moved (#1284, ADR-0136).

    A member moved when its ``molecule_id`` is gone from ``/molecules`` (a new trace
    generation replaced it) and no current row is surely it. Either no row carries its
    ``molecule_key``, because the new extraction found it more than ``match_px`` away, or
    several rows do and none holds the input that the member was fitted on (#2221).
    [`reidealize`][] warns with this class and fits the rest.
    """


@dataclass(frozen=True)
class RefitMembers:
    """The current rows a refit of a stored model fits (#1284, ADR-0136).

    ``molecule_ids`` are the current ``molecule_id`` values of the members, in store
    order; ``moved_keys`` are the ``molecule_key`` values of the members with no sure
    current row, in model order, without repeats.
    """

    molecule_ids: tuple[str, ...]
    moved_keys: tuple[str, ...]


def refit_membership(project: Project | str | PathLike[str], model_name: str) -> RefitMembers:
    """Find the current rows of the members of ``/idealization/{model_name}`` (a read).

    A member is found by its stored ``molecule_id`` while that row is in ``/molecules``.
    A new trace generation gives each molecule a new ``molecule_id`` (ADR-0136), so a
    member whose id is gone is found by its ``molecule_key``: a molecule that did not
    move keeps its key. Each current row answers one member at most, and a row found by
    its id is not taken again by a key. A key can name several rows (§7.10). When more
    free rows carry it than members need one, a member gets a row only if exactly that row
    still holds the input the member was fitted on, by [`input_provenance_hash`][] (#2221).
    A member with no sure row is reported in ``moved_keys``; it is never silently dropped.
    The rows are found whatever their curation label: a stored cohort keeps its rejected
    members.
    """
    import h5py

    from tether.project.core import Project as _Project

    path = project.path if isinstance(project, _Project) else Path(project)
    with h5py.File(path, "r") as f:  # only the membership datasets, not the state paths
        g = _model_group(f, model_name, path)
        stamp = _read_stamp(g)
        stored_keys = [_to_str(x) for x in g["molecule_key"][()]]
    return _members_of(path, stamp, stored_keys)


def _members_of(
    path: Path, stored: StoredIdealization | StalenessStamp, stored_keys: list[str]
) -> RefitMembers:
    """[`refit_membership`][] over a model's stored ids, input hashes and keys, already read."""
    molecules = read_molecules(path)
    stored_ids = stored.molecule_ids
    ids = [_to_str(m) for m in molecules["molecule_id"]]
    row_by_id = {mid: row for row, mid in enumerate(ids)}
    taken = {row_by_id[mid] for mid in stored_ids if mid in row_by_id}
    lost = [
        (key, recorded)
        for mid, key, recorded in zip(stored_ids, stored_keys, stored.input_hashes, strict=True)
        if mid not in row_by_id
    ]
    needed = Counter(key for key, _ in lost)
    free: dict[str, list[int]] = {key: [] for key in needed}
    for row, key in enumerate(map(_to_str, molecules["molecule_key"])):
        if key in free and row not in taken:
            free[key].append(row)
    moved = {key for key, rows in free.items() if len(rows) < needed[key]}
    unclear = {key for key, rows in free.items() if len(rows) > needed[key]}
    for key in free.keys() - unclear:
        taken.update(free[key])
    # Of too many rows, only the ones that still hold the input of a lost member.
    traces = read_traces(path) if unclear else {}
    for (key, recorded), count in Counter(lost).items():
        if key not in unclear:
            continue
        rows = [ids[row] for row in free[key]]
        stamp = StalenessStamp(rows, [recorded] * len(rows), stored.intensity_quantity)
        same = set(rows).difference(_stale_rows(molecules, traces, stamp))
        if len(same) == count:
            taken.update(row_by_id[mid] for mid in same)
        else:
            moved.add(key)
    return RefitMembers(
        tuple(ids[row] for row in sorted(taken)),
        tuple(dict.fromkeys(key for key, _ in lost if key in moved)),
    )


def live_molecule_keys(project: Project | str | PathLike[str], model_name: str) -> list[str]:
    """The model's non-stale molecule keys — the set TDP/dwell analysis includes.

    The complement of [`stale_molecule_keys`][] within one model's molecules: every
    ``molecule_key`` whose current inputs still match the fit, de-duplicated in
    first-seen order. STALE molecules are **excluded from TDP/dwell analysis** (PRD
    §5.1) until a re-idealization ([`reidealize`][]) refreshes them, so analysis never
    mixes a state path with inputs it was not fit on. A ``molecule_key`` that names
    several rows (§7.10) is excluded whole if *any* of its rows went stale (the
    conservative, key-level granularity [`stale_molecule_keys`][] reports at).
    """
    stored = read_idealization(project, model_name)
    stale = set(_stale_keys_for(project, stored))  # one read, shared with the staleness pass
    live: list[str] = []
    for key in stored.molecule_keys:
        if key not in stale and key not in live:
            live.append(key)
    return live


def reidealize(
    project: Project | str | PathLike[str],
    model_name: str,
    *,
    sidecar_python: str | PathLike[str] | None = None,
    nrestarts: int | None = None,
    scratch_dir: str | PathLike[str] | None = None,
    timeout: float | None = DEFAULT_SIDECAR_TIMEOUT,
    require_held_lock: bool = False,
    write_guard: Callable[[], None] | None = None,
    _runner: Callable[..., IdealizationResult] | None = None,
) -> StoredIdealization:
    """Re-fit an existing model over its molecule set with the *current* inputs.

    The headless half of the "one-click re-idealize" a STALE model offers (PRD §5.1):
    reads the stored model's molecule set + fit configuration (``model_type``,
    ``intensity_quantity``, and the state count — the same fixed ``nstates`` or a fresh
    max-ELBO sweep over the recorded grid) and re-runs [`idealize_molecules`][] with
    ``overwrite=True``. A model with no ELBO keeps its stored state count, also when an
    older Tether recorded that the ELBO selected it (#936).
    The refreshed model's provenance hashes are recomputed from the
    current corrections, so the previously-stale molecules read live again. The stored
    cohort is preserved even when one of its members is now rejected; rejection filters
    new default selections, not the explicit membership of an existing model. The cohort
    is selected by [`refit_membership`][]: by its stored ``molecule_ids``, so a rejected
    row that shares a ``molecule_key`` with a member (§7.10) stays out of it, and, for a
    member a new trace generation gave a new ``molecule_id``, by its ``molecule_key``
    (ADR-0136). A member that moved is left out with a [`RefitMembersMoved`][] warning
    that names its key; when no member is left, the refit is refused (``ValueError``).
    The new model records the condition that the stored one records (#2222).
    ``_runner`` is the same private sidecar test seam as [`idealize_molecules`][], and
    ``require_held_lock`` and ``write_guard`` are forwarded to it.
    """
    import warnings  # noqa: PLC0415

    from tether.project.core import Project as _Project

    stored = read_idealization(project, model_name)
    path = project.path if isinstance(project, _Project) else Path(project)
    members = _members_of(path, stored, list(stored.molecule_keys))
    if members.moved_keys:
        warnings.warn(
            f"{len(members.moved_keys)} member(s) of the model {model_name!r} moved in a "
            "new trace generation and are not refitted: " + ", ".join(members.moved_keys),
            RefitMembersMoved,
            stacklevel=2,
        )
    if stored.nstates_selected_by == "fixed" or _has_no_elbo(stored.model_type):
        nstates: int | None = stored.nstates
        nstates_grid = NSTATES_GRID_DEFAULT
    else:
        nstates = None
        nstates_grid = (
            tuple(sorted(stored.elbo_by_nstates))
            if stored.elbo_by_nstates
            else NSTATES_GRID_DEFAULT
        )
    extra = {} if _runner is None else {"_runner": _runner}
    return idealize_molecules(
        project,
        molecule_ids=members.molecule_ids,
        model_type=stored.model_type,
        nstates=nstates,
        nstates_grid=nstates_grid,
        model_name=model_name,
        intensity_quantity=stored.intensity_quantity,
        sidecar_python=sidecar_python,
        nrestarts=nrestarts,
        scratch_dir=scratch_dir,
        timeout=timeout,
        overwrite=True,
        include_rejected=True,
        require_held_lock=require_held_lock,
        write_guard=write_guard,
        condition=stored.condition,
        **extra,
    )
