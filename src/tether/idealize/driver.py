# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless tMAVEN sidecar driver — vbFRET round-trip (PRD §4.3, §7.4, Appendix D.2).

This is the base-environment half of the idealization hand-off. It writes the
selected molecules to an SMD ([`tether.idealize.write_smd`][]), launches the
**isolated sidecar interpreter** on `tether.idealize._sidecar_runner` to
drive ``tmaven.maven.maven_class`` headlessly, then reads the resulting
Appendix-D.2 ``model`` file back into a [`StateModel`][] and derives
per-molecule state paths and dwell segments.

Why a subprocess and not an in-process import: tMAVEN pins ``numpy<2`` + PyQt5
(the sidecar lock), which is deliberately *isolated* from Tether's base stack
(PySide6 / current numpy) — they cannot share a process (PRD §4.1, §4.3,
ADR-0004/0006). The driver therefore communicates over the filesystem (the SMD
in, the model out) and a one-line JSON status on stdout. The de-risk recon
(M0.5 S1) confirmed ``maven_class.__init__`` builds plain objects and does not
spawn a Qt app, so it runs headless under ``QT_QPA_PLATFORM=offscreen``.

The sidecar interpreter is located via the ``sidecar_python`` argument, then the
``TETHER_SIDECAR_PYTHON`` environment variable, then the installer's sibling
``envs/sidecar`` derived from `sys.prefix` (ADR-0049/0051 — a shortcut or
``PATH``-shim launch never runs the conda ``activate.d`` hook that exports the
variable). There is still no hard-coded path: the last step resolves relative to the
running interpreter, so any env built from ``sidecar/conda-lock.yml`` (with tMAVEN
installed) works, and a development checkout simply falls through to the error.

The live round-trip is exercised by ``@pytest.mark.sidecar`` tests, which are
**deselected from the CI matrix** (CI has no sidecar env); the pure model-reader
and dwell logic are covered by ordinary unit tests.
"""

from __future__ import annotations

import json
import numbers
import operator
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from tether.idealize._sidecar_runner import STATUS_PREFIX
from tether.idealize.smd import DEFAULT_GROUP, read_smd

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from os import PathLike

#: Environment variable naming the sidecar interpreter (overridden by the arg).
SIDECAR_ENV_VAR = "TETHER_SIDECAR_PYTHON"
#: Root group of a tMAVEN model file (Appendix D.2).
MODEL_GROUP = "model"
#: State index assigned to frames outside the analysis window / not idealized.
NO_STATE = -1
#: Default timeout for the tMAVEN SMD open-check (`check_smd_opens`). No fit
#: runs, but a cold ``tmaven``/Numba import is not instant, so the window is generous
#: (mirrors the startup liveness probe, `supervisor.DEFAULT_PROBE_TIMEOUT`).
DEFAULT_OPEN_CHECK_TIMEOUT = 120.0
#: Default per-idealization-call timeout in seconds (§11.2). The **one** source of
#: truth for it: every public surface that forwards a ``timeout`` to `run_vbfret`
#: defaults to this name rather than repeating the number, so the value cannot drift
#: between the driver, the project-level functions and the documented default.
#:
#: It lives here rather than in `tether.idealize.supervisor` — where it was first
#: written and from where it is still re-exported — because the supervisor imports the
#: driver, so the reverse direction would be an import cycle.
DEFAULT_SIDECAR_TIMEOUT = 1800.0

_RUNNER = Path(__file__).with_name("_sidecar_runner.py")


class SidecarError(RuntimeError):
    """The sidecar process failed (non-zero exit, crash, or reported error).

    ``transient`` distinguishes a **process-level** failure a fresh process may
    recover (a crash or timeout — the default) from a **deterministic** one the
    sidecar cleanly reported (a fit error on this data), which a restart cannot fix.
    [`tether.idealize.supervisor.supervise_idealize`][] retries only transient
    failures.
    """

    def __init__(self, *args: object, transient: bool = True) -> None:
        super().__init__(*args)
        self.transient = transient


@dataclass
class StateModel:
    """An ensemble idealization model (the Appendix D.2 ``model`` group).

    ``means``/``variances``/``tmatrix`` describe the states; ``idealized`` is the
    ``(n_molecules, n_frames)`` float FRET level per frame (NaN outside each
    molecule's analysis window), and ``ran`` lists the SMD-order indices of the
    molecules the model was fit on.

    ``rates``/``pi``/``frac``/``priors`` are the **population-model** members of the
    Appendix-D.2 ``model`` group (PRD §10): ``rates`` is the N×N transition-rate
    matrix (``@rate_type='Transition Matrix'``); ``pi`` is the **unnormalized**
    variational Dirichlet posterior over the initial state (concentration parameters
    — tMAVEN's ``pik = pi0 + Σ responsibilities``; divide by ``pi.sum()`` for the
    initial-state *probability* vector, not the stored array directly); ``frac`` is
    the **normalized** state-population vector (sums to 1); and ``priors`` are the
    variational prior hyperparameters (the ``priors/`` subgroup — ``a_prior``,
    ``b_prior``, ``beta_prior``, ``mu_prior``, ``pi_prior``, ``tm_prior``). All are
    optional: [`read_model`][] reads each when the model file carries it and leaves
    it ``None`` otherwise (a threshold/k-means model has no rate matrix or priors).

    ``trace_level`` holds the **per-trace** models tMAVEN writes under the
    ``trace_level/`` subgroup, keyed by SMD molecule index: each is a
    [`StateModel`][] with that trace's own ``means``, ``nstates``, ``elbo``,
    ``norm_tmatrix`` and its ``idealized`` row (1-D). A per-trace vbFRET model
    (``model_type="vbfret"``) carries its result only there, and its ensemble
    ``means`` are NaN. ``None`` when the file has no such subgroup.

    ``elbo`` is the evidence lower bound of a variational fit. ``log_likelihood`` is the score
    of a maximum-likelihood fit. The two are kept apart because a likelihood has no penalty for
    more states, so it must never select a number of states as an ELBO does (PRD §7.4).

    ``consensus`` is the consensus VB-HMM whose levels a ``threshold_vbconhmm`` fit divides in
    two, with its own ``elbo``. ``None`` for every other fit.
    """

    model_type: str
    nstates: int
    means: np.ndarray
    variances: np.ndarray | None = None
    tmatrix: np.ndarray | None = None
    norm_tmatrix: np.ndarray | None = None
    elbo: float | None = None
    dtype: str = "FRET"
    likelihood: np.ndarray | None = None
    ran: np.ndarray = field(default_factory=lambda: np.empty(0, dtype="int64"))
    idealized: np.ndarray | None = None
    rates: np.ndarray | None = None
    pi: np.ndarray | None = None
    frac: np.ndarray | None = None
    priors: dict[str, np.ndarray] | None = None
    trace_level: dict[int, StateModel] | None = None
    log_likelihood: float | None = None
    consensus: StateModel | None = None


@dataclass(frozen=True)
class Dwell:
    """A single contiguous dwell in one molecule's idealized state path."""

    molecule_index: int  # index into the SMD molecule order
    state: int  # state index into StateModel.means (a per-trace model: that trace's means)
    start: int  # first frame of the dwell
    length: int  # number of frames


@dataclass
class IdealizationResult:
    """Outcome of a headless vbFRET round-trip.

    ``state_paths`` maps each idealized SMD molecule index to its integer state
    path (``NO_STATE`` outside the window). For a per-trace vbFRET model the
    indices are that trace's own states (sorted as its per-trace ``means``), not
    states shared across molecules. ``molecule_keys`` carries the
    Tether ``molecule_key`` of each SMD molecule (from the superset group) when
    present, so a result row maps back to its store molecule without relying on
    order; the general scrambled-order return leg is handled separately by
    [`tether.idealize.match_return_leg`][].
    """

    model: StateModel
    state_paths: dict[int, np.ndarray]
    dwells: list[Dwell]
    model_path: Path
    status: dict
    molecule_keys: list[str] | None = None


@dataclass(frozen=True)
class SMDOpenCheck:
    """What tMAVEN's own loader parsed from an SMD (the standalone-GUI load path).

    Produced by [`check_smd_opens`][], which drives the exact loader the standalone
    tMAVEN GUI's *File → Load SMD* uses. ``n_molecules``/``n_frames``/``n_channels`` are
    the trace dimensions tMAVEN read; ``raw_shape``/``raw_sum`` fingerprint the loaded
    intensities so a caller can assert the trace data survived the hand-off; and
    ``pre_list``/``post_list`` are the per-trace analysis windows tMAVEN read back from
    the ``tMAVEN`` group (the windows Tether rides along, PRD §7.4).
    """

    n_molecules: int
    n_frames: int
    n_channels: int
    raw_shape: tuple[int, ...]
    raw_sum: float
    pre_list: np.ndarray
    post_list: np.ndarray
    classes: np.ndarray


def _decode(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def path_by_frame(path: np.ndarray, name: str, where: str) -> np.ndarray:
    """A per-molecule path array as ``(n_molecules, n_frames)`` (#2133).

    tMAVEN's ebFRET writes its idealized path with an extra last axis of length 1, and
    Tether stored it so before #2133. That axis is dropped here. An array of up to two
    dimensions is returned as it is. Any other shape raises `ValueError`, whose message
    gives ``where`` and ``name``: a longer axis holds more than one value for a frame,
    and there is no rule to choose one.
    """
    if path.ndim <= 2:
        return path
    if path.ndim == 3 and path.shape[-1] == 1:
        return path[:, :, 0]
    raise ValueError(
        f"{where}: {name!r} has shape {path.shape}; expected (molecules, frames), "
        "or that with a last axis of length 1"
    )


def read_model(path: str | PathLike[str], group: str = MODEL_GROUP) -> StateModel:
    """Read a tMAVEN/Appendix-D.2 ``model`` HDF5 file into a [`StateModel`][].

    Tolerant of optional members: only ``mean`` (state levels) is required;
    ``var``/``tmatrix``/``norm_tmatrix``/``idealized``/``likelihood``/``ran`` are
    read when present. An optional array member that is an HDF5 group rather than
    a dataset (older tMAVEN builds store ``rates`` that way) reads as absent.
    ``elbo`` is the final ELBO (``likelihood[-1, 0]``). A ``likelihood`` that is one number is
    the ``log_likelihood`` of a maximum-likelihood fit, and ``elbo`` is then ``None``. An
    ``idealized`` array with the extra last axis of an ebFRET fit reads as
    ``(n_molecules, n_frames)``
    ([`path_by_frame`][tether.idealize.driver.path_by_frame]).
    """
    import h5py

    path = Path(path)
    with h5py.File(path, "r") as f:
        if group not in f:
            raise KeyError(f"group {group!r} not found in {path}")
        g = f[group]

        if "mean" not in g:
            raise ValueError(f"{path}: model group has no 'mean' (state levels)")
        means = np.asarray(g["mean"][()], dtype="float64").reshape(-1)
        nstates = int(g["nstates"][()]) if "nstates" in g else int(means.shape[0])

        def _arr(name: str) -> np.ndarray | None:
            # Only a dataset carries an array. Older tMAVEN builds store some members
            # (e.g. ``rates`` under "Dwell Analysis") as an empty group, which reads
            # as absent rather than raising on the ``[()]`` index (#1080).
            member = g.get(name)
            if not isinstance(member, h5py.Dataset):
                return None
            return np.asarray(member[()], dtype="float64")

        idealized = _arr("idealized")
        if idealized is not None:
            idealized = path_by_frame(idealized, "idealized", str(path))

        likelihood = _arr("likelihood")
        elbo, log_likelihood = _scores(likelihood)

        ran = (
            np.asarray(g["ran"][()], dtype="int64").reshape(-1)
            if "ran" in g
            else np.arange(nstates, dtype="int64")[:0]
        )

        model_type = _decode(g.attrs.get("type", "")) or "unknown"
        dtype_val = _decode(g["dtype"][()]) if "dtype" in g else "FRET"

        # The population-model members (Appendix D.2). ``priors`` is a subgroup of
        # named hyperparameter arrays; read every dataset in it (a model without a
        # priors group -- e.g. threshold/k-means -- yields None).
        priors: dict[str, np.ndarray] | None = None
        if "priors" in g and isinstance(g["priors"], h5py.Group):
            pg = g["priors"]
            priors = {
                name: np.asarray(pg[name][()], dtype="float64")
                for name in pg
                if isinstance(pg[name], h5py.Dataset)
            } or None

        trace_level: dict[int, StateModel] | None = None
        if "trace_level" in g and isinstance(g["trace_level"], h5py.Group):
            trace_level = {
                int(key): _read_inner_model(sub)
                for key, sub in g["trace_level"].items()
                if isinstance(sub, h5py.Group) and "mean" in sub
            } or None

        # The model under a "threshold + vbConsensus" fit, which the runner writes as a group.
        consensus = g.get("consensusmodel")
        if not (isinstance(consensus, h5py.Group) and "mean" in consensus):
            consensus = None

        return StateModel(
            model_type=model_type,
            nstates=nstates,
            means=means,
            variances=_arr("var"),
            tmatrix=_arr("tmatrix"),
            norm_tmatrix=_arr("norm_tmatrix"),
            elbo=elbo,
            dtype=dtype_val,
            likelihood=likelihood,
            ran=ran,
            idealized=idealized,
            rates=_arr("rates"),
            pi=_arr("pi"),
            frac=_arr("frac"),
            priors=priors,
            trace_level=trace_level,
            log_likelihood=log_likelihood,
            consensus=None if consensus is None else _read_inner_model(consensus, one_trace=False),
        )


def _scores(likelihood: np.ndarray | None) -> tuple[float | None, float | None]:
    """Return the final ELBO and the log-likelihood in a stored ``likelihood``.

    tMAVEN stores a history of the ELBO for a variational fit, one row for each iteration with
    the total first, and one number for a maximum-likelihood fit.
    """
    if likelihood is None or not likelihood.size:
        return None, None
    if likelihood.ndim == 0:
        return None, float(likelihood)
    return float(likelihood.reshape(likelihood.shape[0], -1)[-1, 0]), None


def _read_inner_model(g, *, one_trace: bool = True) -> StateModel:
    """A model that is stored inside another one, as a [`StateModel`][].

    One entry of the ``trace_level/`` subgroup, with its ``idealized`` row as 1-D, or the
    ``consensusmodel`` of a threshold fit, with one ``idealized`` row for each molecule.
    """

    def _arr(name: str) -> np.ndarray | None:
        return np.asarray(g[name][()], dtype="float64") if name in g else None

    means = np.asarray(g["mean"][()], dtype="float64").reshape(-1)
    likelihood = _arr("likelihood")
    elbo, log_likelihood = _scores(likelihood)
    idealized = _arr("idealized")
    if idealized is not None and one_trace:
        idealized = idealized.reshape(-1)
    return StateModel(
        model_type=_decode(g["type"][()]) if "type" in g else "unknown",
        nstates=int(g["nstates"][()]) if "nstates" in g else int(means.shape[0]),
        means=means,
        variances=_arr("var"),
        tmatrix=_arr("tmatrix"),
        norm_tmatrix=_arr("norm_tmatrix"),
        elbo=elbo,
        likelihood=likelihood,
        idealized=idealized,
        log_likelihood=log_likelihood,
    )


def states_from_idealized(idealized: np.ndarray, means: np.ndarray) -> np.ndarray:
    """Map a float idealized array to integer state indices (nearest mean).

    ``idealized`` is ``(n_molecules, n_frames)``; non-finite entries (outside the
    analysis window) map to [`NO_STATE`][]. Returns an ``int64`` array of the
    same shape.
    """
    idealized = np.asarray(idealized, dtype="float64")
    means = np.asarray(means, dtype="float64").reshape(-1)
    if means.size == 0:
        raise ValueError("means must be non-empty to assign states")
    out = np.full(idealized.shape, NO_STATE, dtype="int64")
    finite = np.isfinite(idealized)
    if finite.any():
        # Nearest state by absolute distance to each state level.
        diffs = np.abs(idealized[finite][:, None] - means[None, :])
        out[finite] = np.argmin(diffs, axis=1).astype("int64")
    return out


def _state_paths_from_model(model: StateModel) -> dict[int, np.ndarray]:
    """Each fitted molecule's integer state path, keyed by SMD molecule index.

    An ensemble model maps every molecule's ``idealized`` row to the nearest of its
    shared ``means`` ([`states_from_idealized`][]). A **per-trace** model (one whose
    ensemble ``means`` are all NaN and which carries ``trace_level``, as
    ``model_type="vbfret"`` writes) has no shared states: each molecule's row maps to
    the nearest of **that trace's own** finite means, and each state index is the
    index of that mean in the trace's ``means`` (a NaN mean is never chosen). A
    molecule with no per-trace model, or whose per-trace model has no finite mean,
    gets no path. Returns ``{}`` when the model has no
    ``idealized`` array.
    """
    if model.idealized is None or not model.means.size:
        return {}
    idealized = np.asarray(model.idealized, dtype="float64")
    if idealized.ndim == 1:
        idealized = idealized[None, :]
    ran = model.ran if model.ran.size else np.arange(idealized.shape[0], dtype="int64")
    ensemble = np.asarray(model.means, dtype="float64").reshape(-1)
    paths: dict[int, np.ndarray] = {}
    if model.trace_level is not None and not np.isfinite(ensemble).any():
        for mol_idx in ran.tolist():
            trace = model.trace_level.get(int(mol_idx))
            if trace is None:
                continue
            means = np.asarray(trace.means, dtype="float64").reshape(-1)
            finite = np.flatnonzero(np.isfinite(means))
            if not finite.size:
                continue
            # Nearest of the finite means, then back to its index in ``trace.means``.
            local = states_from_idealized(idealized[mol_idx][None, :], means[finite])[0]
            paths[mol_idx] = np.where(local == NO_STATE, NO_STATE, finite[np.maximum(local, 0)])
        return paths
    all_paths = states_from_idealized(idealized, ensemble)
    for mol_idx in ran.tolist():
        paths[mol_idx] = all_paths[mol_idx]
    return paths


def dwells_from_states(state_path: np.ndarray, molecule_index: int) -> list[Dwell]:
    """Run-length-encode one molecule's 1-D integer state path into dwells.

    Contiguous runs of the same state are emitted as [`Dwell`][] segments;
    [`NO_STATE`][] frames are skipped (they break a run but are not dwells).
    """
    path = np.asarray(state_path, dtype="int64").reshape(-1)
    dwells: list[Dwell] = []
    start = 0
    n = path.shape[0]
    while start < n:
        state = int(path[start])
        end = start + 1
        while end < n and path[end] == state:
            end += 1
        if state != NO_STATE:
            dwells.append(
                Dwell(
                    molecule_index=molecule_index,
                    state=state,
                    start=start,
                    length=end - start,
                )
            )
        start = end
    return dwells


def bundled_sidecar_python() -> Path | None:
    """The installer's sibling sidecar interpreter, or ``None`` outside a bundled install.

    The constructor installer lays the two environments down as siblings —
    ``<prefix>/envs/tether`` and ``<prefix>/envs/sidecar`` (ADR-0049) — and wires
    ``TETHER_SIDECAR_PYTHON`` through a conda ``activate.d`` hook. That hook only runs
    when the environment is *activated*, so a GUI started from a menu shortcut, a
    ``PATH`` shim or a ``.desktop`` entry (ADR-0051) never sees it and idealization
    would fail on an otherwise correct install.

    Deriving the sibling from `sys.prefix` covers every launch path without
    relying on the shell. Returns ``None`` when the sibling is absent — a development
    checkout — so the caller still reports the actionable "set the env var" error
    rather than a confusing missing-path one.
    """
    envs = Path(sys.prefix).parent
    candidate = (
        envs / "sidecar" / "python.exe" if os.name == "nt" else envs / "sidecar" / "bin" / "python"
    )
    return candidate if candidate.exists() else None


def resolve_sidecar_python(sidecar_python: str | PathLike[str] | None) -> Path:
    """Resolve the sidecar interpreter from the argument, environment, or install layout.

    Precedence: the explicit argument, then ``TETHER_SIDECAR_PYTHON``, then the
    installer's sibling ``envs/sidecar`` ([`bundled_sidecar_python`][]). The last
    step is what makes idealization work when the app is launched from a shortcut
    rather than an activated environment.

    Raises a clear [`SidecarError`][] (not a bare ``KeyError``) when none resolves,
    so callers get an actionable message. Both failures are **deterministic
    configuration errors** (``transient=False``): no auto-restart can conjure an
    interpreter mid-run, so [`tether.idealize.supervisor.supervise_idealize`][]
    must fail fast rather than burn the restart budget on them.
    """
    candidate = sidecar_python or os.environ.get(SIDECAR_ENV_VAR) or bundled_sidecar_python()
    if not candidate:
        raise SidecarError(
            "no sidecar interpreter: pass sidecar_python= or set "
            f"{SIDECAR_ENV_VAR} to a Python in an env built from "
            "sidecar/conda-lock.yml with tMAVEN installed",
            transient=False,
        )
    path = Path(candidate)
    if not path.exists():
        raise SidecarError(f"sidecar interpreter does not exist: {path}", transient=False)
    return path


def _sidecar_env() -> dict[str, str]:
    """Subprocess environment for launching the sidecar (headless Qt, sync loader).

    Shared by [`run_vbfret`][] and [`tether.idealize.supervisor.probe_sidecar`][]
    so both launch paths stay in sync.
    """
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env.setdefault("NAPARI_ASYNC", "0")
    return env


def _check_seed(seed: object) -> int | None:
    """Return ``seed`` as a plain ``int``, or ``None``; refuse anything else.

    Only integer types pass: `numbers.Integral`, which holds ``int`` and
    the NumPy integer types, never ``bool`` (nor ``numpy.bool_``, which is not
    registered as integral). A float such as ``3.0`` is refused although it
    equals an integer (issue #839), and so is a string such as ``"3"``. The
    check runs before the sidecar starts.
    """
    if seed is None:
        return None
    if isinstance(seed, bool) or not isinstance(seed, numbers.Integral):
        raise ValueError(f"seed must be a non-negative integer or None, got {seed!r}")
    value = operator.index(seed)
    if value < 0:
        raise ValueError(f"seed must be a non-negative integer or None, got {seed!r}")
    return value


def run_vbfret(
    smd_path: str | PathLike[str],
    *,
    sidecar_python: str | PathLike[str] | None = None,
    model_type: str = "vbconhmm",
    nstates: int = 2,
    group: str = DEFAULT_GROUP,
    nrestarts: int | None = None,
    model_out: str | PathLike[str] | None = None,
    timeout: float | None = DEFAULT_SIDECAR_TIMEOUT,
    seed: int | None = None,
    prefs: Mapping[str, object] | None = None,
) -> IdealizationResult:
    """Run a headless vbFRET-family idealization on an existing SMD file.

    Parameters
    ----------
    smd_path:
        An SMD-HDF5 file (e.g. written by [`tether.idealize.write_smd`][]).
    sidecar_python:
        The sidecar interpreter; falls back to ``$TETHER_SIDECAR_PYTHON``.
    model_type:
        One of the keys in `tether.idealize._sidecar_runner._DISPATCH`
        (default ``"vbconhmm"`` — the consensus VB-HMM behind the reference
        model fixture and the M0.5 parity target). The keys are
        ``"vbconhmm"`` and ``"ebhmm"`` (the population HMMs),
        ``"vbconhmm_modelselection"`` and ``"ebhmm_modelselection"`` (the same,
        choosing the number of states), ``"vbgmm_vbhmm"`` (a VB-HMM of each
        trace, then a variational-Bayes Gaussian mixture of the idealized levels,
        choosing the number of states of the mixture), ``"kmeans_vbhmm"`` (a VB-HMM of
        each trace, then k-means of the idealized levels, with a fixed number of
        states), ``"vbgmm"`` (tMAVEN's plain variational-Bayes
        Gaussian mixture, no HMM: its model has type ``"vb GMM"``) and
        ``"vbfret"`` (per-trace vbFRET: one VB-HMM per trace, each choosing its own
        number of states up to ``nstates``; the result is in
        ``StateModel.trace_level`` and the model has type
        ``"vb HMM_model selection"``). Seven more keys run the other modelers of
        tMAVEN (ADR-0185): ``"threshold"``, ``"kmeans"``, ``"mlgmm"`` (the
        maximum-likelihood Gaussian mixture), ``"kmeans_mlhmm"`` (a
        maximum-likelihood HMM of each trace, then k-means of the idealized levels),
        ``"threshold_vbhmm"`` and ``"threshold_vbconhmm"`` (a VB-HMM of each trace, or
        the consensus VB-HMM, then a threshold on the idealized levels) and
        ``"mlhmm"`` (a maximum-likelihood HMM of each trace, with its states in
        ``StateModel.trace_level``).
    nstates:
        Number of states (for fixed-``nstates`` model types: ``"vbconhmm"``,
        ``"ebhmm"``, ``"kmeans_vbhmm"`` and ``"vbgmm"``; for ``"vbfret"``, the most
        states one trace may choose). Each of the seven other keys takes it too, except
        ``"threshold"``. For the two that end in a threshold it is the number of states
        of the HMM before the threshold, and the model always has two.
    nrestarts:
        Optional override of tMAVEN's restart count (lower = faster, for tests). K-means,
        the threshold and the maximum-likelihood models make one start, whatever it says.
    timeout:
        Seconds before the sidecar is killed (``None`` to wait indefinitely).
    seed:
        Optional non-negative integer that makes the fit reproducible: the same
        SMD, settings and seed give the same model on the same build. ``None``
        (the default) keeps tMAVEN's own behaviour, which draws its starting
        points from operating-system entropy, so two fits of one file differ
        (PRD §7.4). The sidecar seeds both random streams tMAVEN's fits draw from
        (issue #311; ADR-0075, and
        `tether.idealize._sidecar_runner.seed_random_streams`).
    prefs:
        Optional tMAVEN preferences for this fit, by their full names (such as
        ``"modeler.maxiters"``). A name or a value that tMAVEN does not take fails the fit.
        ``None`` keeps every default. A model scan gives its settings here
        ([`tether.idealize.scan`][], #937).

    Returns
    -------
    IdealizationResult
        The fitted model plus per-molecule state paths and dwell segments.
    """
    seed = _check_seed(seed)
    py = resolve_sidecar_python(sidecar_python)
    smd_path = Path(smd_path)
    if not smd_path.exists():
        raise FileNotFoundError(smd_path)

    owns_model_out = model_out is None
    if owns_model_out:
        model_out = smd_path.with_name(smd_path.stem + ".model.hdf5")
    model_out = Path(model_out)

    cmd = [str(py), str(_RUNNER)]
    if seed is not None:
        cmd += ["--seed", str(seed)]
    if prefs is not None:
        cmd += ["--prefs", json.dumps(dict(prefs), sort_keys=True, allow_nan=False)]
    cmd += [
        str(smd_path),
        group,
        model_type,
        str(int(nstates)),
        str(model_out),
    ]
    if nrestarts is not None:
        cmd.append(str(int(nrestarts)))

    env = _sidecar_env()

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        # subprocess.run kills the child on timeout; surface it as a SidecarError
        # (the documented failure mode) with the stderr tail, like the paths below.
        # A hung/killed process is a transient (restart-worthy) failure.
        raise SidecarError(
            f"sidecar idealization timed out after {timeout}s\n"
            f"--- stderr (tail) ---\n{_tail(exc.stderr or '')}",
            transient=True,
        ) from exc
    status = _parse_status(proc.stdout)
    sidecar_ok = status is not None and status.get("ok") is True

    if sidecar_ok and proc.returncode != 0:
        # The sidecar reported success and flushed its status *before* a non-zero exit
        # (a teardown-phase crash of the native PyQt5/Numba stack after the fit). run()
        # writes and closes the model file before that flush, so the on-disk model is
        # complete — salvage it rather than discard a finished (up to 1800 s) fit to a
        # restart. Only a genuinely unreadable model is a transient process failure.
        try:
            model = read_model(model_out)
        except (OSError, KeyError, ValueError) as exc:
            raise SidecarError(
                "sidecar reported success but exited non-zero with no readable model "
                f"(exit {proc.returncode})\n"
                f"--- stderr (tail) ---\n{_tail(proc.stderr)}",
                transient=True,
            ) from exc
    elif not sidecar_ok:
        # A status the sidecar itself emitted with ok=False is a *deterministic* fit
        # failure (bad data, a model that cannot fit these traces) — re-launching the
        # same input only repeats it, so it is not transient. A missing/garbled status
        # (a crash before any output) is a process-level failure — transient and worth a
        # supervised restart (`tether.idealize.supervisor`).
        reported_error = status is not None and status.get("ok") is False
        detail = status.get("error") if status is not None else None
        if status is None:
            reason = "no status emitted"
        else:
            reason = detail or "sidecar reported failure without detail"
        raise SidecarError(
            f"sidecar idealization failed (exit {proc.returncode}): {reason}\n"
            f"--- stderr (tail) ---\n{_tail(proc.stderr)}",
            transient=not reported_error,
        )
    else:
        model = read_model(model_out)

    smd = read_smd(smd_path, group)
    molecule_keys = smd.molecule_keys

    state_paths = _state_paths_from_model(model)
    dwells: list[Dwell] = []
    for mol_idx, row in state_paths.items():
        dwells.extend(dwells_from_states(row, mol_idx))

    return IdealizationResult(
        model=model,
        state_paths=state_paths,
        dwells=dwells,
        model_path=model_out,
        status=status,
        molecule_keys=molecule_keys,
    )


def run_vbconhmm(
    smd_path: str | PathLike[str], *, nstates: int = 2, **kwargs
) -> IdealizationResult:
    """Run a headless **consensus VB-HMM** (``vbconhmm``) idealization.

    The global variational-Bayes HMM fit across the SMD's molecules [Bronson2009];
    the default idealizer behind the M0.5 parity target and the reference model
    fixture. A thin named alias for [`run_vbfret`][] with ``model_type`` fixed, so
    the M6 analysis suite has an explicit population-model entry point. All other
    keywords (``sidecar_python``, ``nrestarts``, ``timeout``, ``model_out``,
    ``group``, ``seed``) forward unchanged.
    """
    return run_vbfret(smd_path, model_type="vbconhmm", nstates=nstates, **kwargs)


def run_ebhmm(smd_path: str | PathLike[str], *, nstates: int = 2, **kwargs) -> IdealizationResult:
    """Run a headless **ebFRET** (empirical-Bayes HMM, ``ebhmm``) idealization.

    ebFRET fits a hierarchical/empirical-Bayes HMM that pools information across the
    population of molecules to infer a consensus kinetic model, sharpening rate and
    state estimates that vary widely trace-by-trace [vandeMeent2014]. A thin named
    alias for [`run_vbfret`][] with ``model_type='ebhmm'``; keywords forward as in
    [`run_vbconhmm`][].

    References
    ----------
    [vandeMeent2014] van de Meent, Bronson, Wiggins & Gonzalez. "Empirical Bayes
        methods enable advanced population-level analyses of single-molecule FRET
        experiments." Biophysical Journal (2014).
    """
    return run_vbfret(smd_path, model_type="ebhmm", nstates=nstates, **kwargs)


def _default_run(
    cmd: list[str], env: dict[str, str], timeout: float | None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - cmd is a resolved interpreter + our runner
        cmd,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
        check=False,
    )


def check_smd_opens(
    smd_path: str | PathLike[str],
    *,
    sidecar_python: str | PathLike[str] | None = None,
    group: str = DEFAULT_GROUP,
    timeout: float | None = DEFAULT_OPEN_CHECK_TIMEOUT,
    _run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> SMDOpenCheck:
    """Confirm ``smd_path`` opens in the standalone tMAVEN GUI, via tMAVEN's own loader.

    Launches the sidecar interpreter on `tether.idealize._sidecar_runner`'s
    ``--load-check`` fast path, which drives ``maven.io.load_smdtmaven_hdf5`` — the
    exact loader tMAVEN's *File → Load SMD* menu uses (``pysmd.load_smd_in_hdf5`` for
    the standard ``data``/``sources`` groups plus the per-trace ``tMAVEN`` window/class
    group). A Tether-authored SMD that loads cleanly here is one the standalone GUI
    opens (PRD §7.4, issue #13). No fit runs — this is the scripted half of the M9
    hand-off verification (the manual GUI leg is documented separately).

    Returns an [`SMDOpenCheck`][] with the trace dimensions, a raw-intensity
    checksum, and the analysis windows tMAVEN read back. Raises [`SidecarError`][]
    if the interpreter is unset/missing, the launch fails, the load times out, or
    tMAVEN could not open the file. ``_run`` is an injectable subprocess launcher
    (test seam), defaulting to `subprocess.run`.
    """
    py = resolve_sidecar_python(sidecar_python)
    smd_path = Path(smd_path)
    if not smd_path.exists():
        raise FileNotFoundError(smd_path)

    cmd = [str(py), str(_RUNNER), "--load-check", str(smd_path), group]
    env = _sidecar_env()

    runner = _run if _run is not None else _default_run
    try:
        proc = runner(cmd, env, timeout)
    except subprocess.TimeoutExpired as exc:
        raise SidecarError(
            f"tMAVEN SMD open-check timed out after {timeout}s\n"
            f"--- stderr (tail) ---\n{_tail(getattr(exc, 'stderr', None))}",
            transient=True,
        ) from exc
    except OSError as exc:  # interpreter vanished / not executable between resolve + launch
        raise SidecarError(
            f"tMAVEN SMD open-check could not launch: {exc}", transient=True
        ) from exc

    status = _parse_status(proc.stdout or "")
    if proc.returncode == 0 and status is not None and status.get("ok"):
        return SMDOpenCheck(
            n_molecules=int(status["nmol"]),
            n_frames=int(status["nt"]),
            n_channels=int(status.get("ncolors", 0)),
            raw_shape=tuple(int(s) for s in status.get("raw_shape", ())),
            raw_sum=float(status.get("raw_sum", float("nan"))),
            pre_list=np.asarray(status.get("pre_list", []), dtype="int64"),
            post_list=np.asarray(status.get("post_list", []), dtype="int64"),
            classes=np.asarray(status.get("classes", []), dtype="int64"),
        )

    detail = status.get("error") if status is not None else None
    message = detail or f"tMAVEN could not open {smd_path.name} (exit {proc.returncode})"
    tail = _tail(proc.stderr or "")
    if tail:
        message += f"\n--- stderr (tail) ---\n{tail}"
    # A status tMAVEN itself emitted with ok=False is a deterministic open failure (a
    # malformed/non-SMD file); a missing status (a crash before any output) is a
    # process-level failure — transient and worth a retry by any supervising caller.
    reported = status is not None and status.get("ok") is False
    raise SidecarError(message, transient=not reported)


def _parse_status(stdout: str) -> dict | None:
    """Recover the runner's JSON status line (last one wins) from stdout.

    Only a JSON **object** counts: a stray ``STATUS_PREFIX`` line carrying a non-object
    payload (a bare number/string/array) is ignored, so every caller can safely
    ``status.get(...)`` — this keeps [`tether.idealize.supervisor.probe_sidecar`][]'s
    "never raises" contract intact.
    """
    status: dict | None = None
    for line in stdout.splitlines():
        if line.startswith(STATUS_PREFIX):
            try:
                parsed = json.loads(line[len(STATUS_PREFIX) :])
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                status = parsed
    return status


def _tail(text: str | bytes | None, n: int = 40) -> str:
    # TimeoutExpired.stderr can be bytes even under text=True; normalise first.
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    lines = (text or "").splitlines()
    return "\n".join(lines[-n:])
