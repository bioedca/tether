# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Store-integrated one-click idealization (M2 S6, PR-A; FR-IDEALIZE; ADR-0024).

Locks the headless half of "one-click vbFRET from the dock": read selected
molecules' traces from a ``.tether`` -> SMD -> vbFRET -> write
``/idealization/{model}`` back as **additive data** with a per-molecule
input-provenance hash. The sidecar is faked with a canned
:class:`~tether.idealize.IdealizationResult`, so the whole suite is headless and
runs in the base CI matrix; the live ``run_vbfret`` parity is gated separately by
``test_parity_sidecar``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from _synth import step_traces as _step_trace  # noqa: E402
from test_deposits import ApprovalBeside  # noqa: E402
from tether.analysis import (  # noqa: E402
    population_state_number,
    population_transition_density,
    population_transition_sync_histogram2d,
)
from tether.gui.molecule_list import state_counts  # noqa: E402
from tether.idealize import IdealizationResult, StateModel, read_smd  # noqa: E402
from tether.idealize._sidecar_runner import STATUS_PREFIX  # noqa: E402
from tether.idealize.driver import NO_STATE  # noqa: E402
from tether.imaging.aperture import IntegratedTraces  # noqa: E402
from tether.imaging.calibrate import RegistrationMap  # noqa: E402
from tether.imaging.coloc import ColocalizedMolecules  # noqa: E402
from tether.imaging.extract import (  # noqa: E402
    MoleculeTraces,
    MovieMetadata,
    read_molecules,
    write_extraction,
)
from tether.imaging.register import PolyTransform2D  # noqa: E402
from tether.imaging.split import ChannelGeometry  # noqa: E402
from tether.io.filename import parse_filename  # noqa: E402
from tether.io.schema import (  # noqa: E402
    TABLE,
    build_manifest,
    create_project,
    diff_manifest,
    introspect,
)
from tether.project.core import Project  # noqa: E402
from tether.project.correct import (  # noqa: E402
    METHOD_APPARENT_TOGGLE,
    METHOD_CORRECTED,
    compute_corrected_fret,
)
from tether.project.idealize import (  # noqa: E402
    idealize_molecules,
    input_provenance_hash,
    input_trace_hash,
    list_idealizations,
    live_molecule_keys,
    read_idealization,
    read_model_states,
    refit_membership,
    reidealize,
    stale_molecule_keys,
    write_idealization_model,
)
from tether.project.labels import CurationLabel  # noqa: E402
from tether.services.idealize import read_fit_facts  # noqa: E402

_PARSED = parse_filename("Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif")
_WINDOW = 21


def _distinct_coords(n: int) -> np.ndarray:
    """``(n, 2)`` distinct in-frame coordinates (so each molecule_key differs)."""
    return np.array([[12.0 + 1.7 * i, 14.0 + 2.3 * (i % 7)] for i in range(n)], dtype="float64")


# --- store builder (controlled trace values, no imaging pipeline) ------------


def _reg_map() -> RegistrationMap:
    poly = PolyTransform2D(
        a=np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0]),
        b=np.array([0.0, 0.0, 1.0, 0.0, 0.0, 0.0]),
        norm_xy=np.eye(3),
        norm_uv=np.eye(3),
    )
    return RegistrationMap(
        reference_channel=1,
        moving_channel=2,
        ref_to_moving=poly,
        moving_to_ref=poly,
        rms_residual=0.1,
        n_control_points=100,
    )


def _integrated(intensity: np.ndarray) -> IntegratedTraces:
    intensity = np.asarray(intensity, dtype="float64")
    n = intensity.shape[0]
    background = np.full_like(intensity, 100.0)
    return IntegratedTraces(
        intensity=intensity,
        total=intensity + background,
        background=background,
        valid=np.ones(n, dtype=bool),
    )


def _build_store(
    path: Path,
    donor_intensity: np.ndarray,
    acceptor_intensity: np.ndarray,
    *,
    movie_id: str = "mov-1",
    sha: str = "a" * 64,
    coords: np.ndarray | None = None,
) -> tuple[Project, list[str]]:
    """Write a ``.tether`` with controlled donor/acceptor *corrected* traces.

    Bypasses the movie-integration pipeline: builds :class:`MoleculeTraces`
    directly so the ``/traces/{donor,acceptor}_corrected`` values (the fit input)
    are exactly ``donor_intensity`` / ``acceptor_intensity``. Pass ``coords`` to
    control donor positions (e.g. two in one quantum bin → a shared molecule_key).
    """
    donor_intensity = np.asarray(donor_intensity, dtype="float64")
    acceptor_intensity = np.asarray(acceptor_intensity, dtype="float64")
    n, t = donor_intensity.shape
    coords = _distinct_coords(n) if coords is None else np.asarray(coords, dtype="float64")
    mols = ColocalizedMolecules(
        donor_xy=coords,
        acceptor_xy=coords,
        acceptor_detected=np.zeros(n, dtype=bool),
        donor_index=np.arange(n, dtype=np.intp),
        acceptor_index=np.full(n, -1, dtype=np.intp),
    )
    traces = MoleculeTraces(
        donor=_integrated(donor_intensity),
        acceptor=_integrated(acceptor_intensity),
        donor_patches=np.zeros((n, _WINDOW, _WINDOW), dtype="float32"),
        acceptor_patches=np.zeros((n, _WINDOW, _WINDOW), dtype="float32"),
        window=_WINDOW,
        disk_radius=3.0,
        ring_inner=6.0,
        ring_outer=8.0,
        bg_window=10,
    )
    movie = MovieMetadata(
        movie_id=movie_id,
        sha256=sha,
        n_frames=t,
        height=64,
        width=64,
        donor_geometry=ChannelGeometry(crop=(1, 1, 64, 64)),
        acceptor_geometry=ChannelGeometry(crop=(1, 65, 64, 128)),
    )
    create_project(path, overwrite=True)
    write_extraction(
        path,
        movie=movie,
        molecules=mols,
        traces=traces,
        parsed=_PARSED,
        registration_map=_reg_map(),
    )
    proj = Project.open(path)
    keys = [
        k.decode() if isinstance(k, bytes) else str(k) for k in read_molecules(path)["molecule_key"]
    ]
    return proj, keys


# --- the fake sidecar --------------------------------------------------------


def _fake_result(
    smd_path,
    *,
    nstates: int,
    elbo,
    model_type: str,
    multistate: bool = False,
    degenerate: bool = False,
) -> IdealizationResult:
    """A canned model whose ``idealized`` aligns to the SMD (NaN outside window).

    ``multistate`` fills the window with a mid-trace switch between two distinct
    means (so the state path has >1 level); ``degenerate`` returns a model with no
    ``idealized`` array (the failed-fit path).
    """
    smd = read_smd(smd_path)
    n, t = smd.n_molecules, smd.n_frames
    means = np.linspace(0.2, 0.8, nstates) if nstates > 1 else np.array([0.5])
    pre = smd.pre_list if smd.pre_list is not None else np.zeros(n, dtype=int)
    post = smd.post_list if smd.post_list is not None else np.full(n, t, dtype=int)
    if degenerate:
        idealized = None
    else:
        idealized = np.full((n, t), np.nan)
        for i in range(n):
            lo, hi = int(pre[i]), int(post[i])
            if multistate and means.size > 1 and hi - lo >= 2:
                mid = (lo + hi) // 2
                idealized[i, lo:mid] = means[0]
                idealized[i, mid:hi] = means[-1]
            else:
                idealized[i, lo:hi] = means[0]
    model = StateModel(
        model_type=model_type,
        nstates=nstates,
        means=means,
        variances=np.full(nstates, 0.01),
        tmatrix=np.eye(nstates),
        norm_tmatrix=np.eye(nstates) * 0.9,
        elbo=elbo,
        dtype="FRET",
        idealized=idealized,
        ran=np.arange(n, dtype="int64"),
    )
    return IdealizationResult(
        model=model,
        state_paths={},
        dwells=[],
        model_path=Path(smd_path),
        status={"ok": True},
        molecule_keys=smd.molecule_keys,
    )


def _make_runner(elbo_by_nstates: dict, calls: list, **fake_kwargs):
    def runner(smd_path, *, nstates, model_type="vbconhmm", **_kw):
        # Capture the SMD *now* (the caller cleans up its temp scratch dir on return,
        # so a post-hoc read of the path would find nothing).
        calls.append(
            {
                "smd_path": Path(smd_path),
                "smd": read_smd(smd_path),
                "nstates": int(nstates),
                "model_type": model_type,
            }
        )
        return _fake_result(
            smd_path,
            nstates=int(nstates),
            elbo=elbo_by_nstates[int(nstates)],
            model_type=model_type,
            **fake_kwargs,
        )

    return runner


# --- input-provenance hash ---------------------------------------------------


def _uncorrected_hash(donor_win, acceptor_win, *, pre, post, quantity="corrected") -> str:
    """The composite provenance hash for a freshly-extracted molecule (no corrections).

    ``_build_store`` runs no correction pass, so ``/molecules`` carries the extraction
    defaults (``alpha``/``gamma`` = NaN, ``correction_method`` = ``""``), which fold in
    as the apparent-E identity ``(α=0, γ=1)``.
    """
    return input_provenance_hash(
        donor_win,
        acceptor_win,
        quantity=quantity,
        alpha=float("nan"),
        gamma=float("nan"),
        correction_method="",
        pre=pre,
        post=post,
    )


def test_input_trace_hash_is_deterministic_and_input_sensitive() -> None:
    d = np.array([1.0, 2.0, 3.0])
    a = np.array([4.0, 5.0, 6.0])
    base = input_trace_hash(d, a, "corrected")
    assert base == input_trace_hash(d.copy(), a.copy(), "corrected")  # deterministic
    assert base != input_trace_hash(d + 1e-6, a, "corrected")  # donor change
    assert base != input_trace_hash(d, a + 1e-6, "corrected")  # acceptor change
    assert base != input_trace_hash(d, a, "raw")  # quantity change
    assert base != input_trace_hash(d[:-1], a[:-1], "corrected")  # window length


# --- write + round-trip ------------------------------------------------------


def test_idealize_writes_model_group_and_round_trips(tmp_path) -> None:
    n, t = 3, 30
    proj, keys = _build_store(tmp_path / "e.tether", _step_trace(n, t), _step_trace(n, t) * 0.5)
    calls: list = []
    runner = _make_runner({2: -5.0}, calls)

    stored = idealize_molecules(proj, nstates=2, _runner=runner)

    assert stored.model_name == "vbconhmm"
    assert stored.nstates == 2
    assert stored.nstates_selected_by == "fixed"
    assert stored.molecule_keys == keys
    assert len(stored.input_hashes) == n
    assert stored.idealized.shape == (n, t)
    # states: 0 in-window (single fake level), NO_STATE nowhere (window is full here)
    assert set(np.unique(stored.state_paths)) <= {0, NO_STATE}

    back = read_idealization(proj, "vbconhmm")
    assert back.molecule_keys == stored.molecule_keys
    assert back.input_hashes == stored.input_hashes
    assert back.nstates == 2
    np.testing.assert_allclose(back.means, stored.means)
    np.testing.assert_allclose(back.tmatrix, stored.tmatrix)
    np.testing.assert_allclose(back.norm_tmatrix, stored.norm_tmatrix)  # round-trips
    assert back.norm_tmatrix is not None
    np.testing.assert_array_equal(back.state_paths, stored.state_paths)
    assert list_idealizations(proj) == ["vbconhmm"]


def test_write_guard_runs_after_fit_before_canonical_persistence(tmp_path) -> None:
    proj, _ = _build_store(
        tmp_path / "e.tether",
        _step_trace(2, 20),
        _step_trace(2, 20),
    )
    fitted = False
    runner = _make_runner({2: -1.0}, [])

    def observed_runner(*args, **kwargs):
        nonlocal fitted
        result = runner(*args, **kwargs)
        fitted = True
        return result

    guard_calls = 0

    def reject_persistence() -> None:
        nonlocal guard_calls
        assert fitted
        guard_calls += 1
        raise RuntimeError("destination ownership changed")

    with pytest.raises(RuntimeError, match="destination ownership changed"):
        idealize_molecules(
            proj,
            nstates=2,
            write_guard=reject_persistence,
            _runner=observed_runner,
        )

    assert guard_calls == 1
    assert list_idealizations(proj) == []


def test_guarded_writer_stages_outside_canonical_project(tmp_path) -> None:
    proj, _ = _build_store(
        tmp_path / "guarded.tether",
        _step_trace(1, 20),
        _step_trace(1, 20),
    )
    guard_calls = 0

    def lose_ownership_during_staging() -> None:
        nonlocal guard_calls
        guard_calls += 1
        if list(tmp_path.glob(".guarded.tether.*.idealization.tmp")):
            with h5py.File(proj.path, "r+") as store:
                store["settings"].attrs["successor_sentinel"] = "preserve"
            raise RuntimeError("destination ownership changed during staging")

    with pytest.raises(RuntimeError, match="ownership changed during staging"):
        write_idealization_model(
            proj.path,
            model_name="vbconhmm",
            model_type="vb",
            nstates=2,
            dtype="FRET",
            means=np.array([0.25, 0.75]),
            variances=None,
            tmatrix=None,
            norm_tmatrix=None,
            elbo=None,
            idealized=np.full((1, 20), 0.25),
            state_paths=np.zeros((1, 20), dtype="int64"),
            molecule_keys=["m0"],
            molecule_ids=["i0"],
            input_hashes=["h0"],
            intensity_quantity="corrected",
            selected_by="fixed",
            elbo_by_nstates=None,
            app_version="0",
            created_utc="2026-01-01T00:00:00+00:00",
            overwrite=False,
            write_guard=lose_ownership_during_staging,
        )

    assert guard_calls >= 2
    assert list_idealizations(proj) == []
    with h5py.File(proj.path, "r") as store:
        assert store["settings"].attrs["successor_sentinel"] == "preserve"
        assert list(store["idealization"]) == []
    assert not list(tmp_path.glob(".guarded.tether.*.idealization.tmp"))


def test_a_held_lock_lost_during_the_staged_write_keeps_the_successors_save(tmp_path) -> None:
    """With a caller's guard and ``require_held_lock``, both checks hold at every staged boundary.

    The caller's guard alone (a cancel check, #625) passes, so it is the composed
    held-lock check that must refuse the replace once a successor owns and saves.
    """
    from tether.project.lock import LockedError

    proj, _ = _build_store(
        tmp_path / "held.tether",
        _step_trace(2, 20),
        _step_trace(2, 20),
    )
    stolen = False

    def cancel_check_only() -> None:
        nonlocal stolen
        if not stolen and list(tmp_path.glob(".held.tether.*.idealization.tmp")):
            # A successor takes the project over and saves while the model is staged.
            proj.lock_path.unlink()
            with h5py.File(proj.path, "r+") as store:
                store["settings"].attrs["successor_sentinel"] = "preserve"
            stolen = True

    proj.acquire_lock()
    try:
        with pytest.raises(LockedError):
            idealize_molecules(
                proj,
                nstates=2,
                require_held_lock=True,
                write_guard=cancel_check_only,
                _runner=_make_runner({2: -1.0}, []),
            )
    finally:
        proj.release_lock()
    assert stolen
    assert list_idealizations(proj) == []
    with h5py.File(proj.path, "r") as store:
        assert store["settings"].attrs["successor_sentinel"] == "preserve"
    assert not list(tmp_path.glob(".held.tether.*.idealization.tmp"))


def test_input_hash_matches_windowed_corrected_trace(tmp_path) -> None:
    n, t = 2, 24
    donor = _step_trace(n, t)
    acceptor = _step_trace(n, t) * 0.7
    proj, keys = _build_store(tmp_path / "e.tether", donor, acceptor)
    calls: list = []
    stored = idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, calls))
    # full window [0, t): the recorded composite hash equals a fresh one over the input
    for i in range(len(keys)):
        assert stored.input_hashes[i] == _uncorrected_hash(donor[i], acceptor[i], pre=0, post=t)


# --- auto state-count (max ELBO) ---------------------------------------------


def test_auto_nstates_picks_max_elbo(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(3, 30), _step_trace(3, 30))
    calls: list = []
    # ELBO peaks at nstates=3
    runner = _make_runner({1: -10.0, 2: -5.0, 3: -2.0, 4: -3.0}, calls)

    stored = idealize_molecules(proj, nstates=None, nstates_grid=(1, 2, 3, 4), _runner=runner)

    assert [c["nstates"] for c in calls] == [1, 2, 3, 4]  # swept the whole grid
    assert stored.nstates == 3
    assert stored.nstates_selected_by == "max-elbo"
    assert stored.elbo == -2.0
    assert stored.elbo_by_nstates == {1: -10.0, 2: -5.0, 3: -2.0, 4: -3.0}
    assert read_idealization(proj, "vbconhmm").elbo_by_nstates == stored.elbo_by_nstates


def test_fixed_nstates_runs_once(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(2, 20), _step_trace(2, 20))
    calls: list = []
    stored = idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, calls))
    assert [c["nstates"] for c in calls] == [2]
    assert stored.nstates_selected_by == "fixed"
    assert stored.elbo_by_nstates is None


# --- selection ---------------------------------------------------------------


def test_subset_selection_by_key_preserves_request_order(tmp_path) -> None:
    n, t = 3, 24
    # ``_step_trace`` switches at a different frame for each molecule, and the acceptor is
    # scaled, so every (molecule, channel) trace is distinct: a row of the wrong molecule or
    # of the wrong channel is visible in the SMD data and in the provenance hash (#729 PRJ-F6).
    donor = _step_trace(n, t)
    acceptor = _step_trace(n, t) * 0.5
    proj, keys = _build_store(tmp_path / "e.tether", donor, acceptor)
    calls: list = []
    requested_rows = [2, 0]  # reversed subset
    requested = [keys[i] for i in requested_rows]
    stored = idealize_molecules(proj, requested, nstates=2, _runner=_make_runner({2: -1.0}, calls))

    assert stored.molecule_keys == requested
    smd = calls[-1]["smd"]
    assert smd.n_molecules == 2
    assert smd.molecule_keys == requested  # SMD carries the requested selection order
    # ... and each SMD row carries the trace of the molecule its key names, not only the key.
    assert smd.raw.shape == (2, t, 2)
    for j, i in enumerate(requested_rows):
        np.testing.assert_array_equal(smd.raw[j, :, 0], donor[i])
        np.testing.assert_array_equal(smd.raw[j, :, 1], acceptor[i])
        assert stored.input_hashes[j] == _uncorrected_hash(donor[i], acceptor[i], pre=0, post=t)


def test_missing_key_raises(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(1, 12), _step_trace(1, 12))
    with pytest.raises(KeyError, match="no molecule with molecule_key"):
        idealize_molecules(proj, ["not-a-real-key"], nstates=2, _runner=_make_runner({2: 0.0}, []))


def test_unknown_quantity_raises(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(1, 12), _step_trace(1, 12))
    with pytest.raises(ValueError, match="intensity_quantity"):
        idealize_molecules(
            proj, intensity_quantity="bogus", nstates=2, _runner=_make_runner({2: 0.0}, [])
        )


def test_uses_raw_quantity_when_requested(tmp_path) -> None:
    n, t = 2, 18
    donor_corr = _step_trace(n, t)
    proj, keys = _build_store(tmp_path / "e.tether", donor_corr, donor_corr * 0.5)
    calls: list = []
    stored = idealize_molecules(
        proj, intensity_quantity="raw", nstates=2, _runner=_make_runner({2: -1.0}, calls)
    )
    # raw = corrected + 100 bg (see _integrated); the SMD donor channel must be the RAW trace
    smd = calls[-1]["smd"]
    np.testing.assert_allclose(smd.raw[0, :, 0], donor_corr[0] + 100.0)
    assert stored.intensity_quantity == "raw"


# --- overwrite guard ---------------------------------------------------------


def test_refuses_overwrite_then_replaces(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(2, 20), _step_trace(2, 20))
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -5.0}, []))
    with pytest.raises(FileExistsError, match="already exists"):
        idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -9.0}, []))
    stored = idealize_molecules(
        proj, nstates=3, overwrite=True, _runner=_make_runner({3: -9.0}, [])
    )
    assert stored.nstates == 3
    assert read_idealization(proj, "vbconhmm").nstates == 3
    # the stage-then-swap leaves no transient group behind
    assert list_idealizations(proj) == ["vbconhmm"]
    with h5py.File(proj.path, "r") as f:
        assert list(f["idealization"].keys()) == ["vbconhmm"]


def test_distinct_model_names_coexist(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(2, 20), _step_trace(2, 20))
    idealize_molecules(proj, model_name="vbfret", nstates=2, _runner=_make_runner({2: -5.0}, []))
    idealize_molecules(proj, model_name="consensus", nstates=3, _runner=_make_runner({3: -4.0}, []))
    assert list_idealizations(proj) == ["consensus", "vbfret"]


# --- analysis window ---------------------------------------------------------


def test_analysis_window_bounds_the_fit_and_hash(tmp_path) -> None:
    n, t = 1, 30
    donor = _step_trace(n, t)
    acceptor = _step_trace(n, t) * 0.6
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, donor, acceptor)
    # trim the analysis window to [5, 20)
    lo, hi = 5, 20
    with h5py.File(path, "r+") as f:  # read-modify-write the compound table
        table = f["molecules"]["table"][:]
        table["analysis_window"][0] = (lo, hi)
        f["molecules"]["table"][:] = table
    calls: list = []
    stored = idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, calls))

    smd = calls[-1]["smd"]
    assert int(smd.pre_list[0]) == lo
    assert int(smd.post_list[0]) == hi
    # the state path is NO_STATE outside the window and defined inside
    assert np.all(stored.state_paths[0, :lo] == NO_STATE)
    assert np.all(stored.state_paths[0, hi:] == NO_STATE)
    assert np.all(stored.state_paths[0, lo:hi] != NO_STATE)
    # the input hash covers only the windowed slice + the window bounds
    assert stored.input_hashes[0] == _uncorrected_hash(
        donor[0, lo:hi], acceptor[0, lo:hi], pre=lo, post=hi
    )


# --- staleness ---------------------------------------------------------------


def test_stale_keys_flag_changed_inputs(tmp_path) -> None:
    n, t = 3, 24
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    assert stale_molecule_keys(proj, "vbconhmm") == []  # nothing changed yet

    # mutate molecule row 0's corrected donor trace in place -> its input diverges
    with h5py.File(path, "r+") as f:
        f["traces"]["donor_corrected"][0, :] += 500.0
    stale = stale_molecule_keys(proj, "vbconhmm")
    assert stale == [keys[0]]


# --- staleness: correction factors + per-factor re-flag scope (§5.1) ----------


def _set_factors(path, *, alpha=None, gamma=None, method=None, rows=None) -> None:
    """Directly write per-molecule correction factors into ``/molecules`` (test control).

    Bypasses the photobleach→α→γ pipeline to set an *effective applied* correction on
    chosen ``rows`` (all rows when ``rows is None``), so a staleness scope can be
    exercised without the full estimator chain.
    """
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        idx = range(table.shape[0]) if rows is None else rows
        for i in idx:
            if alpha is not None:
                table["alpha"][i] = alpha
            if gamma is not None:
                table["gamma"][i] = gamma
            if method is not None:
                table["correction_method"][i] = method
        f["molecules"]["table"][:] = table


def test_applying_corrections_restales_whole_cohort(tmp_path) -> None:
    # The primary M3 scenario: an idealization fit on the apparent-E substrate goes
    # stale once real corrections are applied (the corrected-FRET inputs changed).
    n, t = 3, 24
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    assert stale_molecule_keys(proj, "vbconhmm") == []

    # set finite α/γ and stamp the methods via the real correction writer
    _set_factors(path, alpha=0.05, gamma=1.2)
    summary = compute_corrected_fret(path)
    assert summary.n_corrected == n
    assert sorted(stale_molecule_keys(proj, "vbconhmm")) == sorted(keys)


def test_global_alpha_shift_restales_whole_cohort(tmp_path) -> None:
    n, t = 3, 24
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    _set_factors(path, alpha=0.05, gamma=1.2, method=METHOD_CORRECTED)
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    assert stale_molecule_keys(proj, "vbconhmm") == []

    # applied α is purely global -> an α recalibration re-stales EVERY molecule (§5.1)
    _set_factors(path, alpha=0.09)
    assert sorted(stale_molecule_keys(proj, "vbconhmm")) == sorted(keys)


def test_gamma_median_shift_restales_fallback_only(tmp_path) -> None:
    n, t = 4, 24
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    _set_factors(path, alpha=0.05, method=METHOD_CORRECTED)
    # rows 0,1 carry their OWN γ; rows 2,3 run on the population-median fallback (1.20)
    _set_factors(path, gamma=1.10, rows=[0])
    _set_factors(path, gamma=1.30, rows=[1])
    _set_factors(path, gamma=1.20, rows=[2, 3])
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    assert stale_molecule_keys(proj, "vbconhmm") == []

    # the fallback median shifts 1.20 -> 1.25: only the fallback molecules' applied γ
    # moves, so ONLY they re-stale — the own-γ molecules are untouched (§5.1)
    _set_factors(path, gamma=1.25, rows=[2, 3])
    stale = stale_molecule_keys(proj, "vbconhmm")
    assert sorted(stale) == sorted([keys[2], keys[3]])
    assert keys[0] not in stale
    assert keys[1] not in stale


def test_apparent_toggle_flip_restales(tmp_path) -> None:
    n, t = 2, 20
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    _set_factors(path, alpha=0.05, gamma=1.2, method=METHOD_CORRECTED)
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    assert stale_molecule_keys(proj, "vbconhmm") == []

    # flip to apparent E: effective factors fall to (α=0, γ=1) -> every molecule re-stales
    _set_factors(path, method=METHOD_APPARENT_TOGGLE)
    assert sorted(stale_molecule_keys(proj, "vbconhmm")) == sorted(keys)


def test_stored_factor_change_under_apparent_does_not_restale(tmp_path) -> None:
    # A stored α/γ change while a molecule stays on apparent E must NOT re-stale it:
    # the effective applied correction (0, 1) is unchanged (the corrected-E is unused).
    n, t = 2, 20
    path = tmp_path / "e.tether"
    proj, _keys = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    _set_factors(path, alpha=0.0, gamma=1.0, method=METHOD_APPARENT_TOGGLE)
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    assert stale_molecule_keys(proj, "vbconhmm") == []

    _set_factors(path, alpha=0.2, gamma=3.0)  # method stays apparent-toggle
    assert stale_molecule_keys(proj, "vbconhmm") == []


# --- staleness: TDP/dwell exclusion + one-click re-idealize (§5.1) ------------


def test_live_keys_exclude_stale_molecules(tmp_path) -> None:
    n, t = 3, 24
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    assert live_molecule_keys(proj, "vbconhmm") == keys  # all live initially

    with h5py.File(path, "r+") as f:  # mutate row 1 -> stale
        f["traces"]["donor_corrected"][1, :] += 400.0
    assert stale_molecule_keys(proj, "vbconhmm") == [keys[1]]
    # STALE molecules are excluded from the analysis (TDP/dwell) set
    assert live_molecule_keys(proj, "vbconhmm") == [keys[0], keys[2]]


def test_reidealize_refreshes_stale_model(tmp_path) -> None:
    n, t = 3, 24
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    _set_factors(path, alpha=0.05, gamma=1.2, method=METHOD_CORRECTED)
    assert sorted(stale_molecule_keys(proj, "vbconhmm")) == sorted(keys)  # all stale

    refreshed = reidealize(proj, "vbconhmm", _runner=_make_runner({2: -1.0}, []))
    assert refreshed.nstates == 2  # re-fit at the same fixed state count
    assert stale_molecule_keys(proj, "vbconhmm") == []
    assert live_molecule_keys(proj, "vbconhmm") == keys


def test_reidealize_preserves_stored_cohort_after_member_is_rejected(tmp_path) -> None:
    n, t = 3, 24
    proj, keys = _build_store(
        tmp_path / "e.tether",
        _step_trace(n, t),
        _step_trace(n, t) * 0.5,
    )
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    proj.reject(keys[1])
    calls = []

    refreshed = reidealize(
        proj,
        "vbconhmm",
        _runner=_make_runner({2: -1.0}, calls),
    )

    assert refreshed.molecule_keys == keys
    assert calls[0]["smd"].molecule_keys == keys


def test_reidealize_leaves_out_a_rejected_row_that_shares_a_members_key(tmp_path) -> None:
    """A refit keeps the stored rows, not every row that carries a stored key (§7.10).

    Rows 0 and 1 share one ``molecule_key`` and row 1 is rejected, so the first fit
    stores rows 0 and 2 only. Selecting the refit by key with rejected rows included
    would add row 1; selecting by the stored ``molecule_id`` does not.
    """
    n, t = 3, 24
    path = tmp_path / "e.tether"
    proj, _ = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    with h5py.File(path, "r+") as f:
        mol = f["molecules"][TABLE][:]
        mol["molecule_key"][1] = mol["molecule_key"][0]
        mol["curation_label"][1] = int(CurationLabel.REJECT)
        f["molecules"][TABLE][:] = mol
        ids = [_to_str(x) for x in mol["molecule_id"]]
    first = idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    assert first.molecule_ids == [ids[0], ids[2]]
    calls: list[dict] = []

    refreshed = reidealize(proj, "vbconhmm", _runner=_make_runner({2: -1.0}, calls))

    assert refreshed.molecule_ids == [ids[0], ids[2]]
    assert len(calls[0]["smd"].molecule_keys) == 2


# --- the exact rows, by molecule_id (#2221) ------------------------------------


def _shared_key_store(path: Path) -> tuple[Project, list[str]]:
    """Molecules 0 and 1 in condition A, 2 and 3 in B; 0 and 2 share one ``molecule_key``."""
    proj, _ = _build_store(path, _step_trace(4, 24), _step_trace(4, 24) * 0.5)
    with h5py.File(path, "r+") as f:
        mol = f["molecules"][TABLE][:]
        mol["molecule_key"][2] = mol["molecule_key"][0]
        mol["condition_id"] = ["cond-A", "cond-A", "cond-B", "cond-B"]
        f["molecules"][TABLE][:] = mol
    return proj, [_to_str(x) for x in mol["molecule_id"]]


def _new_ids(path: Path, *rows: int) -> list[str]:
    """Give ``rows`` a new ``molecule_id``, as a new trace generation does; return all ids."""
    with h5py.File(path, "r+") as f:
        mol = f["molecules"][TABLE][:]
        for row in rows:
            mol["molecule_id"][row] = f"new-{row}"
        f["molecules"][TABLE][:] = mol
    return [_to_str(x) for x in mol["molecule_id"]]


def test_molecule_ids_select_exactly_those_rows_in_the_order_given(tmp_path) -> None:
    proj, ids = _shared_key_store(tmp_path / "e.tether")
    calls: list[dict] = []
    runner = _make_runner({2: -1.0}, calls)

    idealize_molecules(proj, molecule_ids=[ids[1], ids[0]], nstates=2, _runner=runner)

    stored = read_idealization(Project.open(proj.path), "vbconhmm")
    assert stored.molecule_ids == [ids[1], ids[0]]
    np.testing.assert_array_equal(calls[0]["smd"].raw[0, :, 0], _step_trace(4, 24)[1])


def test_molecule_ids_leave_out_a_rejected_row_unless_included(tmp_path) -> None:
    proj, ids = _shared_key_store(tmp_path / "e.tether")
    with h5py.File(proj.path, "r+") as f:
        mol = f["molecules"][TABLE][:]
        mol["curation_label"][2] = int(CurationLabel.REJECT)
        f["molecules"][TABLE][:] = mol
    runner = _make_runner({2: -1.0}, [])
    chosen = {"molecule_ids": ids[2:], "nstates": 2, "overwrite": True, "_runner": runner}

    assert idealize_molecules(proj, **chosen).molecule_ids == [ids[3]]
    assert idealize_molecules(proj, include_rejected=True, **chosen).molecule_ids == ids[2:]


def test_a_bad_selection_by_id_is_refused_before_a_fit(tmp_path) -> None:
    proj, ids = _shared_key_store(tmp_path / "e.tether")
    calls: list[dict] = []
    fit = {"nstates": 2, "_runner": _make_runner({2: -1.0}, calls)}

    with pytest.raises(KeyError, match="no molecule with molecule_id.*'gone'"):
        idealize_molecules(proj, molecule_ids=[ids[0], "gone"], **fit)
    with pytest.raises(ValueError, match="more than once"):
        idealize_molecules(proj, molecule_ids=[ids[0], ids[0]], **fit)
    with pytest.raises(ValueError, match="not by both"):
        idealize_molecules(proj, ["key"], molecule_ids=[ids[0]], **fit)
    with pytest.raises(ValueError, match="no molecules selected"):
        idealize_molecules(proj, molecule_ids=[], **fit)
    assert calls == [] and list_idealizations(proj) == []


def test_the_dialog_fits_and_counts_the_molecules_of_its_condition(tmp_path, monkeypatch) -> None:
    from tether.gui.idealize_project import (
        ProjectFit,
        accepted_counts,
        fit_project,
        skipped_molecules,
    )
    from tether.services.curation_finish import undecided_rules

    _gui_sidecar_found(monkeypatch)
    proj, ids = _shared_key_store(tmp_path / "e.tether")
    keys = [_to_str(k) for k in read_molecules(proj.path)["molecule_key"]]
    conditions = ("cond-A", "cond-B")

    def label(*labels: int) -> None:
        with h5py.File(proj.path, "r+") as f:
            mol = f["molecules"][TABLE][:]
            mol["curation_label"] = labels
            f["molecules"][TABLE][:] = mol

    def fitted(condition: str | None) -> tuple[list[int], dict[str, int]]:
        fit = ProjectFit(nstates=2, condition=condition)
        proj.acquire_lock()
        try:
            result = fit_project(proj, fit, _runner=_make_runner({2: -1.0}, []))
        finally:
            proj.release_lock()
        stored = read_idealization(Project.open(proj.path), "vbconhmm")
        rows = [ids.index(mid) for mid in stored.molecule_ids]
        return rows, skipped_molecules(proj, fit, result, keys)

    label(1, 1, 1, 1)
    assert accepted_counts(proj, conditions) == {None: 4, "cond-A": 2, "cond-B": 2}
    assert read_fit_facts(proj).accepted == {None: 4, "cond-A": 2, "cond-B": 2}
    assert fitted("cond-A") == ([0, 1], {})
    assert fitted("cond-B") == ([2, 3], {})
    label(1, 1, 0, 1)  # row 2 is undecided and has the key of row 0, which is accepted
    assert accepted_counts(proj, conditions) == {None: 3, "cond-A": 2, "cond-B": 1}
    rules = undecided_rules(proj, conditions)
    assert {c: rule.open for c, rule in rules.items()} == {
        None: {ids[2]},
        "cond-A": frozenset(),
        "cond-B": {ids[2]},
    }
    assert fitted(None) == ([0, 1, 3], {"undecided": 1})
    assert fitted("cond-B") == ([3], {"undecided": 1})
    label(1, 1, -1, 1)
    assert fitted(None) == ([0, 1, 3], {"rejected": 1})


@pytest.mark.parametrize(
    ("fitted", "renewed", "changed", "members", "moved"),
    [
        ((2, 3), (2,), (), (2, 3), ()),  # row 0 has the key too, but not the fitted input
        ((2,), (2,), (), (2,), ()),
        ((1, 2, 3), (2,), (), (1, 2, 3), ()),
        ((0, 1, 2, 3), (0, 2), (0, 2), (0, 1, 2, 3), ()),  # both rows of the key are members
        ((2, 3), (2, 3), (2, 3), (3,), (2,)),  # row 3 is the only one with its key
        ((1, 2), (2,), (2,), (1,), (2,)),  # row 0 is of the condition of row 1: still not it
        ((2, 3), (2,), (2,), (3,), (2,)),
    ],
)
def test_a_refit_takes_a_row_by_its_key_only_when_the_choice_is_clear(
    tmp_path, fitted, renewed, changed, members, moved
) -> None:
    proj, ids = _shared_key_store(tmp_path / "e.tether")
    runner = _make_runner({2: -1.0}, [])
    idealize_molecules(proj, molecule_ids=[ids[i] for i in fitted], nstates=2, _runner=runner)
    keys = [_to_str(k) for k in read_molecules(proj.path)["molecule_key"]]
    ids = _new_ids(proj.path, *renewed)
    with h5py.File(proj.path, "r+") as f:  # another input, as a new extraction can give
        for row in changed:
            f["traces/donor_corrected"][row] = f["traces/donor_corrected"][row] + 1.0

    found = refit_membership(Project.open(proj.path), "vbconhmm")

    assert found.molecule_ids == tuple(ids[i] for i in members)
    assert found.moved_keys == tuple(keys[i] for i in moved)


def test_reidealize_repeats_the_max_elbo_sweep_over_the_recorded_grid(tmp_path) -> None:
    # A model chosen by maximum ELBO is re-fitted with a new sweep over the grid it
    # recorded, not with its old state count (#727, PRJ-F9). The grid differs from
    # NSTATES_GRID_DEFAULT, and the new fit prefers another state count.
    n, t = 3, 24
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(n, t), _step_trace(n, t) * 0.5)
    first = idealize_molecules(
        proj,
        nstates=None,
        nstates_grid=(2, 3, 5),
        _runner=_make_runner({2: -1.0, 3: -4.0, 5: -9.0}, []),
    )
    assert (first.nstates, first.nstates_selected_by) == (2, "max-elbo")
    _set_factors(path, alpha=0.05, gamma=1.2, method=METHOD_CORRECTED)
    assert sorted(stale_molecule_keys(proj, "vbconhmm")) == sorted(keys)

    calls: list = []
    refreshed = reidealize(
        proj, "vbconhmm", _runner=_make_runner({2: -6.0, 3: -2.0, 5: -7.0}, calls)
    )

    assert [c["nstates"] for c in calls] == [2, 3, 5]
    assert refreshed.nstates == 3
    assert refreshed.nstates_selected_by == "max-elbo"
    assert refreshed.elbo_by_nstates == {2: -6.0, 3: -2.0, 5: -7.0}
    back = read_idealization(proj, "vbconhmm")
    assert (back.nstates, back.nstates_selected_by) == (3, "max-elbo")
    assert back.elbo_by_nstates == refreshed.elbo_by_nstates
    assert stale_molecule_keys(proj, "vbconhmm") == []


def test_a_refit_of_a_model_with_no_elbo_keeps_its_stored_state_count(tmp_path) -> None:
    """An older Tether let such a fit select its count, and said that the ELBO did it (#936)."""
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(1, 12), _step_trace(1, 12))
    idealize_molecules(
        proj, model_type="kmeans_vbhmm", nstates=2, _runner=_make_runner({2: 0.0}, [])
    )
    with h5py.File(proj.path, "r+") as f:
        f["idealization/kmeans_vbhmm"].attrs["nstates_selected_by"] = "max-elbo"
        f["idealization/kmeans_vbhmm"].attrs["elbo_by_nstates"] = '{"2": null, "3": null}'
    calls: list = []
    refreshed = reidealize(proj, "kmeans_vbhmm", _runner=_make_runner({2: 0.0, 3: 0.0}, calls))
    assert (refreshed.nstates, refreshed.nstates_selected_by) == (2, "fixed")
    assert len(calls) == 1


def test_project_live_and_reidealize_delegators(tmp_path) -> None:
    n, t = 2, 20
    proj, keys = _build_store(tmp_path / "e.tether", _step_trace(n, t), _step_trace(n, t) * 0.5)
    proj.idealize(nstates=2, _runner=_make_runner({2: -3.0}, []))
    assert proj.live_idealization_keys("vbconhmm") == keys

    _set_factors(proj.path, alpha=0.05, gamma=1.2, method=METHOD_CORRECTED)
    assert sorted(proj.stale_idealization_keys("vbconhmm")) == sorted(keys)
    proj.reidealize("vbconhmm", _runner=_make_runner({2: -3.0}, []))
    assert proj.stale_idealization_keys("vbconhmm") == []


def test_project_reidealize_rejects_locked_project(tmp_path) -> None:
    # reidealize is a canonical mutator, so a foreign single-writer lock must refuse
    # it at the _assert_writable boundary (§5.4), like every other Project mutator.
    from tether.project import lock
    from tether.project.lock import LockedError, LockIdentity

    n, t = 2, 20
    proj, _keys = _build_store(tmp_path / "e.tether", _step_trace(n, t), _step_trace(n, t) * 0.5)
    proj.idealize(nstates=2, _runner=_make_runner({2: -3.0}, []))
    # a DIFFERENT writer (host/user/pid) holds the lock -> this handle may not write
    lock.acquire(proj.path, identity=LockIdentity(host="OTHER-HOST", user="other", pid=999))
    with pytest.raises(LockedError):
        proj.reidealize("vbconhmm", _runner=_make_runner({2: -3.0}, []))


def test_idealization_rechecks_lock_after_runner_before_store_write(tmp_path) -> None:
    from tether.project import lock
    from tether.project.lock import LockedError, LockIdentity

    n, t = 2, 20
    proj, _keys = _build_store(
        tmp_path / "e.tether",
        _step_trace(n, t),
        _step_trace(n, t) * 0.5,
    )
    proj.acquire_lock()
    foreign = LockIdentity(host="OTHER-HOST", user="other", pid=999)
    foreign_lock = None
    base_runner = _make_runner({2: -3.0}, [])

    def stealing_runner(*args, **kwargs):
        nonlocal foreign_lock
        result = base_runner(*args, **kwargs)
        foreign_lock = lock.acquire(proj.path, identity=foreign, steal=True)
        return result

    try:
        with pytest.raises(LockedError):
            idealize_molecules(proj, nstates=2, _runner=stealing_runner)
        assert list_idealizations(proj) == []
    finally:
        if foreign_lock is not None:
            assert lock.release(proj.path, foreign_lock)


def _gui_sidecar_found(monkeypatch) -> None:
    """Let the project fit's startup probe pass; the fake runner does the fitting."""
    from tether.idealize.supervisor import ProbeResult
    from tether.services import idealize as service

    monkeypatch.setattr(service, "_probe", lambda _supervision: ProbeResult(True, "fake"))


def test_gui_idealization_requires_held_nonce_before_store_write(tmp_path, monkeypatch) -> None:
    from tether.gui.idealize_project import ProjectFit
    from tether.gui.shell import make_store_idealizer
    from tether.project import lock
    from tether.project.lock import LockIdentity
    from tether.services.base import CommandFailed

    n, t = 2, 20
    proj, keys = _build_store(
        tmp_path / "e.tether",
        _step_trace(n, t),
        _step_trace(n, t) * 0.5,
    )
    proj.accept(keys[0])
    proj.acquire_lock()
    _gui_sidecar_found(monkeypatch)
    foreign = LockIdentity(host="OTHER-HOST", user="other", pid=999)
    base_runner = _make_runner({2: -3.0}, [])

    def steal_and_release_runner(*args, **kwargs):
        result = base_runner(*args, **kwargs)
        stolen = lock.acquire(proj.path, identity=foreign, steal=True)
        assert lock.release(proj.path, stolen)
        return result

    idealizer = make_store_idealizer(proj, _runner=steal_and_release_runner)
    with pytest.raises(CommandFailed, match="locked"):
        idealizer(ProjectFit(nstates=2))
    assert list_idealizations(proj) == []


def test_the_gui_project_fit_refuses_a_handle_that_holds_no_lock(tmp_path, monkeypatch) -> None:
    # The window's project fit always runs on its retained session (#625): a handle that
    # holds no lock is refused before anything is written.
    from tether.gui.idealize_project import ProjectFit
    from tether.gui.shell import make_store_idealizer
    from tether.services.base import CommandFailed

    n, t = 2, 20
    proj, keys = _build_store(
        tmp_path / "e.tether",
        _step_trace(n, t),
        _step_trace(n, t) * 0.5,
    )
    proj.accept(keys[0])
    _gui_sidecar_found(monkeypatch)
    idealizer = make_store_idealizer(Project.open(proj.path), _runner=_make_runner({2: -3.0}, []))
    with pytest.raises(CommandFailed):
        idealizer(ProjectFit(nstates=2))
    assert list_idealizations(proj) == []


def test_idealize_excludes_rejected_rows_unless_explicitly_included(tmp_path) -> None:
    n, t = 2, 20
    proj, keys = _build_store(
        tmp_path / "e.tether",
        _step_trace(n, t),
        _step_trace(n, t) * 0.5,
    )
    proj.reject(keys[0])
    calls: list[dict] = []
    runner = _make_runner({2: -3.0}, calls)

    with pytest.raises(ValueError, match="no molecules selected"):
        idealize_molecules(proj, [keys[0]], nstates=2, _runner=runner)
    assert calls == []

    stored = idealize_molecules(
        proj,
        [keys[0]],
        nstates=2,
        include_rejected=True,
        _runner=runner,
    )
    assert stored.molecule_keys == [keys[0]]
    assert len(calls) == 1
    assert calls[0]["nstates"] == 2


# --- schema freeze -----------------------------------------------------------


def test_writing_idealization_is_additive_only(tmp_path) -> None:
    path = tmp_path / "e.tether"
    proj, _ = _build_store(path, _step_trace(2, 20), _step_trace(2, 20))
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    with h5py.File(path, "r") as f:
        current = introspect(f)
    # the frozen skeleton is intact; the model subgroup is additive data only
    assert diff_manifest(build_manifest(), current) == []


# --- empty store -------------------------------------------------------------


def test_empty_store_raises(tmp_path) -> None:
    path = tmp_path / "empty.tether"
    create_project(path, overwrite=True)
    with pytest.raises(ValueError, match="no extracted molecules"):
        idealize_molecules(path, nstates=2, _runner=_make_runner({2: 0.0}, []))


# --- Project delegators ------------------------------------------------------


def test_project_delegators(tmp_path) -> None:
    proj, keys = _build_store(tmp_path / "e.tether", _step_trace(2, 20), _step_trace(2, 20))
    stored = proj.idealize(nstates=2, _runner=_make_runner({2: -3.0}, []))
    assert stored.nstates == 2
    assert proj.list_idealizations() == ["vbconhmm"]
    assert proj.read_idealization("vbconhmm").molecule_keys == keys
    assert proj.stale_idealization_keys("vbconhmm") == []


# --- unique molecule_id join + multistate round-trip -------------------------


def test_molecule_ids_are_unique_and_round_trip(tmp_path) -> None:
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(3, 20), _step_trace(3, 20))
    stored = idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    store_ids = [_to_str(x) for x in read_molecules(path)["molecule_id"]]
    assert stored.molecule_ids == store_ids
    assert len(set(stored.molecule_ids)) == len(stored.molecule_ids)  # unique
    assert read_idealization(proj, "vbconhmm").molecule_ids == store_ids


def _to_str(v) -> str:
    return v.decode() if isinstance(v, bytes) else str(v)


def test_multistate_state_path_round_trips(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(2, 30), _step_trace(2, 30))
    stored = idealize_molecules(
        proj, nstates=2, _runner=_make_runner({2: -1.0}, [], multistate=True)
    )
    in_window = stored.state_paths[stored.state_paths != NO_STATE]
    assert len(np.unique(in_window)) >= 2  # a genuine 2-state path, not a flat line
    np.testing.assert_array_equal(
        read_idealization(proj, "vbconhmm").state_paths, stored.state_paths
    )


# --- the extra axis of an ebFRET path (#2133) ---------------------------------


def _as_ebfret(result: IdealizationResult, width: int = 1) -> IdealizationResult:
    """The same fit with ``idealized`` as ``(molecules, frames, width)``."""
    result.model.idealized = np.repeat(result.model.idealized[:, :, None], width, axis=2)
    return result


def _store_the_old_way(path: Path, model_name: str, width: int = 1) -> None:
    """Rewrite a stored model's paths with the extra axis that Tether stored before #2133."""
    with h5py.File(path, "r+") as f:
        group = f["idealization"][model_name]
        for member in ("idealized", "state_path"):
            wide = np.repeat(group[member][()][:, :, None], width, axis=2)
            del group[member]
            group.create_dataset(member, data=wide, compression="gzip")


def test_an_ebfret_model_file_is_stored_as_molecules_by_frames(tmp_path, monkeypatch) -> None:
    """Model file -> driver -> project: only the sidecar process itself is faked."""
    n, t = 3, 30
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(n, t), _step_trace(n, t))

    def fake_sidecar(cmd, **_kw):
        smd_path, model_out = cmd[2], cmd[6]
        model = _fake_result(
            smd_path, nstates=2, elbo=-1.0, model_type="ebhmm", multistate=True
        ).model
        with h5py.File(model_out, "w") as f:
            group = f.create_group("model")
            group["mean"] = model.means
            group["idealized"] = model.idealized[:, :, None]
        return subprocess.CompletedProcess(
            cmd, 0, stdout=STATUS_PREFIX + '{"ok": true}\n', stderr=""
        )

    monkeypatch.setattr(subprocess, "run", fake_sidecar)
    idealize_molecules(proj, model_type="ebhmm", nstates=2, sidecar_python=sys.executable)

    with h5py.File(proj.path, "r") as f:
        group = f["idealization"]["ebhmm"]
        assert group["idealized"].shape == (n, t)
        assert group["state_path"].shape == (n, t)
        states = group["state_path"][()]
    np.testing.assert_array_equal(states, np.repeat([[0] * 15 + [1] * 15], n, axis=0))


def test_a_model_stored_with_the_extra_axis_reads_with_no_refit(tmp_path) -> None:
    n, t = 3, 30
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(n, t), _step_trace(n, t))
    runner = _make_runner({2: -1.0}, [], multistate=True)
    stored = idealize_molecules(proj, model_type="ebhmm", nstates=2, _runner=runner)
    _store_the_old_way(proj.path, "ebhmm")

    back = read_idealization(proj, "ebhmm")

    np.testing.assert_array_equal(back.idealized, stored.idealized)
    np.testing.assert_array_equal(back.state_paths, stored.state_paths)
    density = population_transition_density(proj, model_name="ebhmm")
    assert (density.n_molecules, density.n_transitions) == (n, n)  # one step per molecule


def test_a_path_with_a_wide_extra_axis_is_refused(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(2, 30), _step_trace(2, 30))
    fit = _make_runner({2: -1.0}, [])

    with pytest.raises(ValueError, match=r"the fitted model: 'idealized' has shape \(2, 30, 2\)"):
        idealize_molecules(
            proj, nstates=2, _runner=lambda *a, **k: _as_ebfret(fit(*a, **k), width=2)
        )
    assert list_idealizations(proj) == []


def test_a_stored_path_with_a_wide_extra_axis_is_refused_where_it_is_used(tmp_path) -> None:
    proj, keys = _build_store(tmp_path / "e.tether", _step_trace(2, 30), _step_trace(2, 30))
    fit = _make_runner({2: -1.0}, [])
    idealize_molecules(proj, nstates=2, _runner=fit)
    _store_the_old_way(proj.path, "vbconhmm", width=2)

    # What needs no path still reads, so the model can be listed and fitted again.
    stored = read_idealization(proj, "vbconhmm")
    assert stored.molecule_keys == keys
    assert stale_molecule_keys(proj, "vbconhmm") == []
    assert read_fit_facts(proj).models["vbconhmm"].n_rows == 2

    # Each use of a path says why, and no analysis comes up empty.
    with pytest.raises(ValueError, match=r"model 'vbconhmm': 'idealized' has shape \(2, 30, 2\)"):
        stored.idealized[0]  # the row that the trace panel draws
    shape = r"model 'vbconhmm': 'state_path' has shape \(2, 30, 2\)"
    with pytest.raises(ValueError, match=shape):
        state_counts(keys, stored.molecule_keys, stored.state_paths)
    for analysis in (
        population_transition_density,
        population_state_number,
        population_transition_sync_histogram2d,
    ):
        with pytest.raises(ValueError, match=shape):
            analysis(proj, model_name="vbconhmm")

    idealize_molecules(proj, nstates=2, overwrite=True, _runner=fit)
    assert read_idealization(proj, "vbconhmm").state_paths.shape == (2, 30)


# --- the states of a model, without its paths (#2064) --------------------------


def test_the_states_of_a_model_read_without_its_paths(tmp_path, monkeypatch) -> None:
    import h5py

    proj, _ = _build_store(tmp_path / "s.tether", _step_trace(3, 30), _step_trace(3, 30))
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    read: list[str] = []
    real = h5py.Dataset.__getitem__

    def recorded(dataset, *args, **kwargs):
        read.append(dataset.name.rsplit("/", 1)[-1])
        return real(dataset, *args, **kwargs)

    monkeypatch.setattr(h5py.Dataset, "__getitem__", recorded)
    states = read_model_states(proj, "vbconhmm")
    assert read == ["mean"]

    # The full reader gives the same values, and the recorder sees the paths it loads.
    full = read_idealization(proj, "vbconhmm")
    assert {"idealized", "state_path"} <= set(read)
    assert states.nstates == full.nstates == 2
    np.testing.assert_array_equal(states.means, full.means)


def test_the_states_of_a_model_with_no_means_and_of_an_absent_model(tmp_path) -> None:
    import h5py

    proj, _ = _build_store(tmp_path / "s.tether", _step_trace(2, 30), _step_trace(2, 30))
    with pytest.raises(KeyError, match="no /idealization/vbconhmm in s.tether"):
        read_model_states(proj.path, "vbconhmm")
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    with h5py.File(proj.path, "r+") as f:
        del f["idealization/vbconhmm/mean"]

    states = read_model_states(proj.path, "vbconhmm")

    assert (states.nstates, states.means) == (2, None)


# --- analysis-window unset fallback ------------------------------------------


def test_windows_fallback_to_frame_range_when_unset(tmp_path) -> None:
    n, t = 1, 24
    donor, acceptor = _step_trace(n, t), _step_trace(n, t) * 0.6
    path = tmp_path / "e.tether"
    proj, _ = _build_store(path, donor, acceptor)
    with h5py.File(path, "r+") as f:  # zero the analysis window -> "unset"
        table = f["molecules"]["table"][:]
        table["analysis_window"][0] = (0, 0)
        f["molecules"]["table"][:] = table
        frame_range = tuple(int(v) for v in table["frame_range"][0])
    calls: list = []
    stored = idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, calls))
    smd = calls[-1]["smd"]
    assert (int(smd.pre_list[0]), int(smd.post_list[0])) == frame_range
    lo, hi = frame_range
    assert stored.input_hashes[0] == _uncorrected_hash(
        donor[0, lo:hi], acceptor[0, lo:hi], pre=lo, post=hi
    )


# --- staleness: removed molecule + duplicate molecule_key --------------------


def test_stale_reports_removed_molecule(tmp_path) -> None:
    n, t = 3, 20
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, _step_trace(n, t), _step_trace(n, t))
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    with h5py.File(path, "r+") as f:  # drop the last molecule row from /molecules
        f["molecules"]["table"].resize((n - 1,))
    assert stale_molecule_keys(proj, "vbconhmm") == [keys[-1]]


def test_duplicate_molecule_key_staleness_is_per_row(tmp_path) -> None:
    # Two donor coords in one 0.1 px quantum bin -> a SHARED molecule_key, but each
    # row keeps a unique molecule_id. Distinct traces so the input hashes differ.
    coords = np.array([[20.0, 20.0], [20.03, 20.0]])
    t = 24
    donor = np.stack([_step_trace(1, t)[0], _step_trace(1, t, low=300.0, high=900.0)[0]])
    acceptor = donor * 0.5
    path = tmp_path / "e.tether"
    proj, keys = _build_store(path, donor, acceptor, coords=coords)
    assert keys[0] == keys[1]  # the §7.10 shared-key case
    ids = [_to_str(x) for x in read_molecules(path)["molecule_id"]]
    assert ids[0] != ids[1]  # but unique ids

    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: -1.0}, []))
    # nothing changed -> no spurious stale from collapsing the shared key
    assert stale_molecule_keys(proj, "vbconhmm") == []
    # change only ROW 1's trace -> the shared key is reported (row-1 change caught,
    # not masked by row 0 as a molecule_key join would)
    with h5py.File(path, "r+") as f:
        f["traces"]["donor_corrected"][1, :] += 500.0
    assert stale_molecule_keys(proj, "vbconhmm") == [keys[0]]


# --- ELBO edge cases: NaN, all-infinite, ties, empty grid --------------------


def test_auto_nstates_ignores_nonfinite_elbo(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(2, 20), _step_trace(2, 20))
    # nstates=1 reports NaN (a degenerate fit); it must never win over finite fits.
    runner = _make_runner({1: float("nan"), 2: -5.0, 3: -2.0}, [])
    stored = idealize_molecules(proj, nstates=None, nstates_grid=(1, 2, 3), _runner=runner)
    assert stored.nstates == 3
    assert stored.elbo == -2.0
    assert stored.elbo_by_nstates[1] == float("-inf")  # NaN normalized to the sentinel
    assert read_idealization(proj, "vbconhmm").elbo_by_nstates[1] == float("-inf")


def test_all_infinite_elbo_prefers_smallest_nstates(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(2, 20), _step_trace(2, 20))
    runner = _make_runner({2: None, 3: None, 4: None}, [])  # every fit reports no ELBO
    stored = idealize_molecules(proj, nstates=None, nstates_grid=(2, 3, 4), _runner=runner)
    assert stored.nstates == 2  # parsimony: smallest state count when nothing is finite


def test_tie_break_prefers_smaller_nstates(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(2, 20), _step_trace(2, 20))
    runner = _make_runner({2: -5.0, 3: -5.0}, [])  # equal ELBO
    stored = idealize_molecules(proj, nstates=None, nstates_grid=(2, 3), _runner=runner)
    assert stored.nstates == 2


def test_empty_nstates_grid_raises(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(1, 12), _step_trace(1, 12))
    with pytest.raises(ValueError, match="nstates_grid must be non-empty"):
        idealize_molecules(proj, nstates=None, nstates_grid=(), _runner=_make_runner({}, []))


def test_degenerate_fit_raises(tmp_path) -> None:
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(1, 12), _step_trace(1, 12))
    runner = _make_runner({2: -1.0}, [], degenerate=True)
    with pytest.raises(ValueError, match="no state path"):
        idealize_molecules(proj, nstates=2, _runner=runner)
    assert list_idealizations(proj) == []  # nothing persisted


def test_population_members_round_trip(tmp_path) -> None:
    """The Appendix-D.2 population members (rates/pi/frac/priors) persist + read back."""
    n, t = 3, 30
    proj, keys = _build_store(tmp_path / "pop.tether", _step_trace(n, t), _step_trace(n, t) * 0.5)

    priors = {
        "a_prior": np.array([2.5, 2.5]),
        "mu_prior": np.array([0.2, 0.8]),
        "tm_prior": np.array([[1.0, 1.0], [1.0, 1.0]]),
    }

    def runner(smd_path, *, nstates, model_type="ebhmm", **_kw):
        res = _fake_result(smd_path, nstates=2, elbo=1.0, model_type=model_type, multistate=True)
        # Attach the population members a real consensus/ebFRET fit would carry.
        res.model.rates = np.array([[0.0, 0.3], [0.2, 0.0]])
        res.model.pi = np.array([80.0, 40.0])  # unnormalized Dirichlet posterior
        res.model.frac = np.array([0.55, 0.45])  # normalized state populations
        res.model.priors = priors
        return res

    stored = idealize_molecules(proj, model_type="ebhmm", nstates=2, _runner=runner)
    # The in-memory result carries them...
    assert stored.model_type == "ebhmm"
    np.testing.assert_array_equal(stored.pi, [80.0, 40.0])
    np.testing.assert_array_equal(stored.frac, [0.55, 0.45])
    assert stored.rates.shape == (2, 2)
    assert set(stored.priors) == set(priors)

    # ...and they round-trip byte-for-byte through /idealization/ebhmm.
    back = read_idealization(proj, "ebhmm")
    assert back.model_type == "ebhmm"
    np.testing.assert_array_equal(back.rates, [[0.0, 0.3], [0.2, 0.0]])
    np.testing.assert_array_equal(back.pi, [80.0, 40.0])
    np.testing.assert_array_equal(back.frac, [0.55, 0.45])
    np.testing.assert_array_equal(back.priors["mu_prior"], [0.2, 0.8])
    assert back.priors["tm_prior"].shape == (2, 2)


def test_model_without_population_members_reads_none(tmp_path) -> None:
    """A fit lacking rates/pi/frac/priors persists + reads them as None (never fabricated)."""
    n, t = 2, 20
    proj, _keys = _build_store(
        tmp_path / "nopop.tether", _step_trace(n, t), _step_trace(n, t) * 0.5
    )
    # _make_runner -> _fake_result builds a StateModel with no population members.
    idealize_molecules(proj, nstates=2, _runner=_make_runner({2: 1.0}, []))
    back = read_idealization(proj, "vbconhmm")
    assert back.rates is None
    assert back.pi is None
    assert back.frac is None
    assert back.priors is None


# NOTE: a *live* store-integrated sidecar test is intentionally not added here.
# `tether.project.idealize` is a base-env module (Python >= 3.11; it uses
# `datetime.UTC`) that spawns the sidecar as a subprocess; it cannot import in the
# isolated sidecar interpreter (older Python) that `sidecar.yml` collects
# `test_*sidecar*.py` under, and the base `test` matrix has no sidecar interpreter.
# The raw fit's §11.2 parity is already gated by `test_parity_sidecar` at the
# `run_vbfret` layer, and the store-integration is fully covered above (faked
# sidecar). See ADR-0024.


@pytest.mark.parametrize(
    ("model_type", "fit"), [("vbfret", "vbFRET"), ("mlhmm", "maximum-likelihood HMM")]
)
def test_a_per_trace_fit_is_refused_before_any_fit(tmp_path, model_type, fit) -> None:
    """``/idealization`` stores one set of means, so a per-trace fit is refused (ADR-0110)."""
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(1, 12), _step_trace(1, 12))
    calls: list = []
    with pytest.raises(ValueError, match=f"per-trace {fit}: each trace has its own states"):
        idealize_molecules(
            proj, model_type=model_type, nstates=4, _runner=_make_runner({4: 0.0}, calls)
        )
    assert calls == []


@pytest.mark.parametrize(
    ("model_type", "nstates", "message"),
    [
        ("threshold", None, "always ends with two states"),
        ("threshold_vbhmm", 3, "always ends with two states"),
        ("threshold_vbconhmm", 3, "always ends with two states"),
        ("kmeans", None, "has no ELBO"),
        ("mlgmm", None, "has no ELBO"),
        ("kmeans_mlhmm", None, "has no ELBO"),
        ("kmeans_vbhmm", None, "has no ELBO"),
    ],
)
def test_a_fit_with_a_wrong_state_count_is_refused_before_any_fit(
    tmp_path, model_type, nstates, message
) -> None:
    """No fit stores a number of states that it does not have, or that nothing selected (#936)."""
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(1, 12), _step_trace(1, 12))
    calls: list = []
    runner = _make_runner(dict.fromkeys(range(1, 5), 0.0), calls)
    with pytest.raises(ValueError, match=message):
        idealize_molecules(proj, model_type=model_type, nstates=nstates, _runner=runner)
    assert calls == []


def test_a_model_with_no_finite_mean_is_not_persisted(tmp_path) -> None:
    """A per-trace result (NaN ensemble means) never becomes all-state-0 stored paths."""
    proj, _ = _build_store(tmp_path / "e.tether", _step_trace(1, 12), _step_trace(1, 12))

    def runner(smd_path, **kwargs):
        result = _fake_result(smd_path, nstates=2, elbo=-1.0, model_type="vb HMM_model selection")
        result.model.means = np.full(2, np.nan)
        return result

    with pytest.raises(ValueError, match="no finite state mean"):
        idealize_molecules(proj, nstates=2, _runner=runner)


def test_an_approval_that_another_thread_records_while_a_fit_is_stored_stays(
    tmp_path, monkeypatch
) -> None:
    """The store of a fit holds the transition lock from its copy to its replace (#2482)."""
    from tether.project import idealize

    proj, keys = _build_store(tmp_path / "e.tether", _step_trace(2, 12), _step_trace(2, 12))
    copy = idealize.copy2
    beside = ApprovalBeside(proj, monkeypatch)

    def copy_then_approve(source, stage) -> None:
        copy(source, stage)
        beside.record()

    monkeypatch.setattr(idealize, "copy2", copy_then_approve)
    proj.acquire_lock()
    try:
        idealize_molecules(
            proj,
            nstates=2,
            write_guard=proj._assert_held_lock,
            _runner=_make_runner({2: -1.0}, []),
        )
        beside.assert_kept()
    finally:
        proj.release_lock()
    assert read_idealization(proj, "vbconhmm").molecule_keys == keys
