# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for the Appendix-D.2 model reader and dwell logic (no sidecar).

These exercise :mod:`tether.idealize.driver` purely in the base environment —
``read_model`` against a synthetic ``model`` HDF5 with known fields, the
``idealized -> state -> dwell`` derivation against known inputs, and the sidecar
interpreter resolution / argument guards. The *live* tMAVEN round-trip is in
``test_sidecar_driver.py`` (``@pytest.mark.sidecar``, deselected from CI).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tether.idealize import (
    NO_STATE,
    Dwell,
    SidecarError,
    StateModel,
    _sidecar_runner,
    dwells_from_states,
    read_model,
    resolve_sidecar_python,
    run_ebhmm,
    run_vbconhmm,
    run_vbfret,
    scan,
    states_from_idealized,
)
from tether.idealize._sidecar_runner import STATUS_PREFIX
from tether.idealize.driver import _parse_status

h5py = pytest.importorskip("h5py")


def _write_model(path, **fields):
    """Write a minimal Appendix-D.2 ``model`` group with the given members.

    A ``_priors`` mapping (name -> array) is written as the nested ``priors/``
    subgroup, mirroring a real tMAVEN export.
    """
    attrs = fields.pop("_attrs", {})
    priors = fields.pop("_priors", None)
    with h5py.File(path, "w") as f:
        g = f.create_group("model")
        for k, v in attrs.items():
            g.attrs[k] = v
        for k, v in fields.items():
            g.create_dataset(k, data=v)
        if priors is not None:
            pg = g.create_group("priors")
            for name, arr in priors.items():
                pg.create_dataset(name, data=arr)
    return path


# --------------------------------------------------------------------------- #
# states_from_idealized
# --------------------------------------------------------------------------- #


def test_states_from_idealized_nearest_mean():
    means = np.array([0.1, 0.9])
    idealized = np.array([[0.1, 0.9, 0.1], [0.9, 0.9, 0.1]])
    states = states_from_idealized(idealized, means)
    assert states.dtype == np.dtype("int64")
    np.testing.assert_array_equal(states, [[0, 1, 0], [1, 1, 0]])


def test_states_from_idealized_nan_is_no_state():
    means = np.array([0.1, 0.9])
    idealized = np.array([[np.nan, 0.9, np.nan, 0.12]])
    states = states_from_idealized(idealized, means)
    np.testing.assert_array_equal(states, [[NO_STATE, 1, NO_STATE, 0]])


def test_states_from_idealized_empty_means_raises():
    with pytest.raises(ValueError, match="means must be non-empty"):
        states_from_idealized(np.zeros((1, 3)), np.array([]))


# --------------------------------------------------------------------------- #
# dwells_from_states
# --------------------------------------------------------------------------- #


def test_dwells_run_length_encode():
    path = np.array([0, 0, 1, 1, 1, 0])
    dwells = dwells_from_states(path, molecule_index=7)
    assert dwells == [
        Dwell(molecule_index=7, state=0, start=0, length=2),
        Dwell(molecule_index=7, state=1, start=2, length=3),
        Dwell(molecule_index=7, state=0, start=5, length=1),
    ]


def test_dwells_skip_no_state_but_break_runs():
    # NO_STATE frames are not dwells, and they split the surrounding same-state run.
    path = np.array([0, NO_STATE, 0])
    dwells = dwells_from_states(path, molecule_index=0)
    assert [(d.state, d.start, d.length) for d in dwells] == [(0, 0, 1), (0, 2, 1)]


def test_dwells_empty_path():
    assert dwells_from_states(np.array([], dtype="int64"), 0) == []


# --------------------------------------------------------------------------- #
# read_model
# --------------------------------------------------------------------------- #


def test_read_model_full(tmp_path):
    mp = tmp_path / "model.hdf5"
    likelihood = np.array([[1.0, 0, 0, 0, 0], [2.0, 0, 0, 0, 0], [3.5, 0, 0, 0, 0]])
    # Three different N×N members with different values, so a reader that swaps any
    # two of them (#736 IDZ-F2) fails the value checks below. The stored
    # ``norm_tmatrix`` is the input of ``analysis/transition_prob.py``.
    tmatrix = np.array([[9.0, 1.0], [1.0, 9.0]])  # transition counts
    norm_tmatrix = np.array([[0.9, 0.1], [0.1, 0.9]])  # row-normalized probabilities
    rates = np.array([[0.0, 0.1], [0.1, 0.0]])
    idealized = np.array([[0.1, 0.9, np.nan], [0.9, 0.9, 0.1]])
    _write_model(
        mp,
        _attrs={"type": "vb Consensus HMM", "rate_type": "Transition Matrix"},
        nstates=2,
        mean=np.array([0.1, 0.9]),
        var=np.array([0.01, 0.02]),
        tmatrix=tmatrix,
        norm_tmatrix=norm_tmatrix,
        rates=rates,
        pi=np.array([80.0, 40.0]),  # unnormalized Dirichlet posterior (sum != 1)
        frac=np.array([0.7, 0.3]),  # normalized state populations (sum == 1)
        idealized=idealized,
        likelihood=likelihood,
        ran=np.array([0, 1]),
        dtype="FRET",
        _priors={
            "a_prior": np.array([2.5, 2.5]),
            "mu_prior": np.array([0.11, 0.84]),
            "tm_prior": np.array([[1.0, 1.0], [1.0, 1.0]]),
        },
    )
    model = read_model(mp)
    assert isinstance(model, StateModel)
    assert model.model_type == "vb Consensus HMM"
    assert model.nstates == 2
    np.testing.assert_array_equal(model.means, [0.1, 0.9])
    np.testing.assert_array_equal(model.variances, [0.01, 0.02])
    np.testing.assert_array_equal(model.tmatrix, tmatrix)
    np.testing.assert_array_equal(model.norm_tmatrix, norm_tmatrix)
    # assert_array_equal treats NaN at the same position as equal.
    np.testing.assert_array_equal(model.idealized, idealized)
    assert model.elbo == pytest.approx(3.5)  # likelihood[-1, 0]
    np.testing.assert_array_equal(model.ran, [0, 1])
    assert model.dtype == "FRET"
    # Appendix-D.2 population members.
    np.testing.assert_array_equal(model.rates, rates)
    np.testing.assert_array_equal(model.pi, [80.0, 40.0])  # stored verbatim, unnormalized
    np.testing.assert_array_equal(model.frac, [0.7, 0.3])
    assert set(model.priors) == {"a_prior", "mu_prior", "tm_prior"}
    np.testing.assert_array_equal(model.priors["mu_prior"], [0.11, 0.84])
    assert model.priors["tm_prior"].shape == (2, 2)


def test_read_model_minimal_only_mean(tmp_path):
    mp = tmp_path / "m.hdf5"
    _write_model(mp, mean=np.array([0.2, 0.5, 0.8]))
    model = read_model(mp)
    assert model.nstates == 3  # inferred from mean length
    assert model.variances is None
    assert model.tmatrix is None
    assert model.idealized is None
    assert model.elbo is None
    assert model.ran.shape == (0,)
    assert model.model_type == "unknown"
    # A model without the population members reads them back as None (never fabricated).
    assert model.rates is None
    assert model.pi is None
    assert model.frac is None
    assert model.priors is None


def test_read_model_empty_priors_group_is_none(tmp_path):
    # A priors group present but empty is treated as absent (None), not {}.
    mp = tmp_path / "emptypriors.hdf5"
    _write_model(mp, mean=np.array([0.2, 0.8]), _priors={})
    assert read_model(mp).priors is None


def test_read_model_rates_group_is_absent(tmp_path):
    # Regression for #1080: older tMAVEN builds (rate type "Dwell Analysis") store
    # ``model/rates`` as an empty HDF5 *group*; it reads as absent, not a TypeError.
    mp = tmp_path / "rates_group.hdf5"
    _write_model(mp, mean=np.array([0.1, 0.5]), tmatrix=np.eye(2))
    with h5py.File(mp, "a") as f:
        f["model"].create_group("rates")
    model = read_model(mp)
    assert model.rates is None
    np.testing.assert_array_equal(model.tmatrix, np.eye(2))


_ARR_MEMBERS = {
    # read_model member name -> StateModel attribute
    "var": "variances",
    "tmatrix": "tmatrix",
    "norm_tmatrix": "norm_tmatrix",
    "likelihood": "likelihood",
    "idealized": "idealized",
    "rates": "rates",
    "pi": "pi",
    "frac": "frac",
}


@pytest.mark.parametrize(("member", "attr"), sorted(_ARR_MEMBERS.items()))
def test_read_model_group_member_is_absent(tmp_path, member, attr):
    # Each optional array member is read only when it is a dataset (#1080).
    mp = tmp_path / f"{member}_group.hdf5"
    _write_model(mp, mean=np.array([0.2, 0.8]))
    with h5py.File(mp, "a") as f:
        f["model"].create_group(member)
    model = read_model(mp)
    assert getattr(model, attr) is None
    if member == "likelihood":
        assert model.elbo is None


def test_read_model_drops_the_unit_state_axis_of_an_ebfret_path(tmp_path):
    # tMAVEN's ebFRET writes ``idealized`` as (molecules, frames, 1) (#2133).
    flat = np.array([[0.2, 0.2, 0.8, np.nan], [0.8, 0.2, 0.2, 0.2]])
    mp = _write_model(tmp_path / "m.hdf5", mean=np.array([0.2, 0.8]), idealized=flat[:, :, None])
    np.testing.assert_array_equal(read_model(mp).idealized, flat)


@pytest.mark.parametrize("shape", [(2, 4, 3), (2, 4, 0), (2, 4, 1, 1)])
def test_read_model_refuses_a_path_with_a_wide_extra_axis(tmp_path, shape):
    # Only a last axis of length 1 is dropped; no other shape is guessed at (#2133).
    mp = _write_model(tmp_path / "m.hdf5", mean=np.array([0.2, 0.8]), idealized=np.zeros(shape))
    with pytest.raises(ValueError, match=r"m\.hdf5: 'idealized' has shape \(2, 4, "):
        read_model(mp)


def test_read_model_requires_mean(tmp_path):
    mp = tmp_path / "nomean.hdf5"
    _write_model(mp, nstates=2)
    with pytest.raises(ValueError, match="no 'mean'"):
        read_model(mp)


def test_read_model_missing_group(tmp_path):
    mp = tmp_path / "empty.hdf5"
    with h5py.File(mp, "w") as f:
        f.create_group("not_model")
    with pytest.raises(KeyError, match="model"):
        read_model(mp)


# --------------------------------------------------------------------------- #
# the other modelers of tMAVEN (#936)
# --------------------------------------------------------------------------- #


def test_read_model_keeps_a_log_likelihood_apart_from_an_elbo(tmp_path):
    """tMAVEN stores one number for a maximum-likelihood fit, which selects no state count."""
    mp = _write_model(
        tmp_path / "ml.hdf5", _attrs={"type": "ml GMM"}, mean=np.array([0.1, 0.9]), likelihood=-7.5
    )
    with h5py.File(mp, "r+") as f:
        for i, value in enumerate((-3.0, -4.0)):
            trace = f.create_group(f"model/trace_level/{i}")
            trace["mean"], trace["likelihood"] = np.array([0.1, 0.9]), value
    model = read_model(mp)
    assert (model.elbo, model.log_likelihood) == (None, -7.5)
    traces = [(t.elbo, t.log_likelihood) for t in model.trace_level.values()]
    assert traces == [(None, -3.0), (None, -4.0)]


def test_read_model_reads_the_consensus_model_before_a_threshold(tmp_path):
    levels = np.array([[0.1, 0.9, np.nan], [0.6, 0.6, 0.1]])
    two = np.where(np.isnan(levels), np.nan, np.where(levels > 0.5, 0.7, 0.1))
    mp = _write_model(
        tmp_path / "threshold.hdf5",
        _attrs={"type": "threshold + vbConsensus"},
        mean=np.array([0.1, 0.7]),
        idealized=two,
    )
    assert read_model(mp).consensus is None
    with h5py.File(mp, "r+") as f:
        stage = f.create_group("model/consensusmodel")
        stage["type"] = "vb Consensus HMM"
        stage["mean"] = np.array([0.1, 0.6, 0.9])
        stage["likelihood"] = np.array([[-9.0, 0.0], [-5.0, 0.0]])
        stage["idealized"] = levels
    model = read_model(mp)
    assert (model.nstates, model.elbo, model.log_likelihood) == (2, None, None)
    stage = model.consensus
    assert (stage.model_type, stage.nstates, stage.elbo) == ("vb Consensus HMM", 3, -5.0)
    np.testing.assert_array_equal(stage.idealized, levels)


def test_the_runner_makes_a_group_of_the_consensus_model_that_tmaven_cannot_export():
    stage = SimpleNamespace(convert_to_dict=lambda: {"mean": 1})
    model = SimpleNamespace(consensusmodel=stage)
    for _ in range(2):  # a second call changes nothing
        _sidecar_runner.make_exportable(model)
        assert model.consensusmodel == {"mean": 1}
    other = SimpleNamespace(mean=1)
    _sidecar_runner.make_exportable(other)
    assert vars(other) == {"mean": 1}


def test_the_runner_refuses_a_fit_with_an_empty_state():
    """tMAVEN gives an empty state a mean of NaN, and the nearest-mean rule then picks it."""
    full = SimpleNamespace(mean=np.array([0.2, 0.8]), var=np.array([0.01, 0.0]))
    _sidecar_runner.require_states(full)
    one_sided = SimpleNamespace(
        mean=np.array([0.2, np.nan]), var=np.array([0.01, np.nan]), threshold=0.5
    )
    with pytest.raises(RuntimeError, match="on one side of the threshold 0.5"):
        _sidecar_runner.require_states(one_sided)
    with pytest.raises(RuntimeError, match="1 of the 3 states have no frame"):
        _sidecar_runner.require_states(
            SimpleNamespace(mean=np.array([0.2, np.nan, 0.8]), var=np.array([0.01, 0.01, 0.01]))
        )


def test_the_runner_refuses_a_state_that_only_clipped_values_gave_a_mean():
    """tMAVEN fits the clipped values and assigns the values before clipping (#936)."""
    fit = {"mean": np.array([0.2, 0.8]), "var": np.array([0.01, 0.01])}
    both = np.array([[0.2, 0.8, np.nan]])
    upper = np.array([[0.8, 0.8, np.nan]])
    _sidecar_runner.require_states(SimpleNamespace(**fit, threshold=0.5, idealized=both))
    with pytest.raises(RuntimeError, match="on one side of the threshold 0.5"):
        _sidecar_runner.require_states(SimpleNamespace(**fit, threshold=0.5, idealized=upper))
    with pytest.raises(RuntimeError, match="1 of the 2 states have no frame"):
        _sidecar_runner.require_states(SimpleNamespace(**fit, type="kmeans", idealized=upper))
    one_level = SimpleNamespace(**fit, threshold=0.5, idealized=upper)
    one_level.consensusmodel = SimpleNamespace(nstates=1)
    with pytest.raises(RuntimeError, match="fit 2 or more states"):
        _sidecar_runner.require_states(one_level)
    # A mixture shares each frame between its states.
    _sidecar_runner.require_states(SimpleNamespace(**fit, type="ml GMM", idealized=upper))


@pytest.mark.parametrize("missing", [None, np.nan])
@pytest.mark.parametrize(
    ("kind", "name"), [("ml HMM", "log_likelihood"), ("threshold + vb HMM", "elbo")]
)
def test_a_sum_with_a_trace_that_has_no_score_is_no_score(kind, name, missing):
    def fit(*parts):
        traces = {i: StateModel(kind, 1, np.array([0.5]), **{name: p}) for i, p in enumerate(parts)}
        return scan.score_of(StateModel(kind, 1, np.array([0.5]), trace_level=traces))[0]

    assert fit(-3.0, -4.0) == -7.0
    assert fit(-3.0, missing) is None
    assert fit(missing) is None


def test_the_sd_of_a_fit_without_clipping_takes_every_frame():
    fret = np.array([[0.1, 0.2, 0.3, 2.4, 2.5, 2.6]])
    model = StateModel(
        "threshold + vb HMM",
        2,
        np.array([0.2, 2.5]),
        variances=np.zeros(2),
        frac=np.array([0.5, 0.5]),
        ran=np.array([0]),
        idealized=np.array([[0.2, 0.2, 0.2, 2.5, 2.5, 2.5]]),
    )
    raw, windows = np.stack([1 - fret, fret], axis=-1), np.array([[0, 6]])
    clipped = scan.state_table(model, raw, windows, clip=(-1.0, 2.0)).sds
    np.testing.assert_allclose(clipped, [0.14826, np.nan])
    every = scan.state_table(model, raw, windows, clip=None).sds
    np.testing.assert_allclose(every, [0.14826, 0.14826])


def test_a_scan_lists_only_the_settings_that_act_on_a_family():
    """tMAVEN reads no restart count for its K-means and maximum-likelihood models."""
    clip = {"clip", "clip_min", "clip_max"}
    assert set(scan.scan_settings("kmeans")) == clip
    for family in ("mlgmm", "kmeans_mlhmm", "mlhmm"):
        assert set(scan.scan_settings(family)) == clip | {"maxiters", "converge"}
    for family, hmm in (("threshold_vbhmm", "kmeans_vbhmm"), ("threshold_vbconhmm", "vbconhmm")):
        expected = {**scan.scan_settings(hmm), "threshold": 0.5}
        assert scan.scan_settings(family) == expected
    # A threshold is a level of the signal, so it can be 0 or less.
    assert scan.parse_scan_settings(["threshold=-0.1"], ["threshold_vbhmm"]) == {"threshold": -0.1}
    for text, family in (("nrestarts=3", "kmeans"), ("threshold=0.4", "vbconhmm")):
        with pytest.raises(ValueError, match="is not a setting of this scan"):
            scan.parse_scan_settings([text], [family])


# --------------------------------------------------------------------------- #
# resolve_sidecar_python & run_vbfret guards
# --------------------------------------------------------------------------- #


def test_resolve_sidecar_python_arg(tmp_path):
    fake = tmp_path / "py.exe"
    fake.write_text("")
    assert resolve_sidecar_python(fake) == fake


def test_resolve_sidecar_python_env(tmp_path, monkeypatch):
    fake = tmp_path / "py.exe"
    fake.write_text("")
    monkeypatch.setenv("TETHER_SIDECAR_PYTHON", str(fake))
    assert resolve_sidecar_python(None) == fake


def _fake_bundle(tmp_path, *, with_sidecar: bool) -> Path:
    """Lay out the installer's sibling envs and return the sidecar interpreter path.

    Mirrors what the constructor installer produces (ADR-0049): the app env at
    ``<root>/envs/tether`` and the sidecar at ``<root>/envs/sidecar``.
    """
    (tmp_path / "envs" / "tether").mkdir(parents=True)
    sidecar = tmp_path / "envs" / "sidecar"
    exe = sidecar / "python.exe" if os.name == "nt" else sidecar / "bin" / "python"
    if with_sidecar:
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("")
    return exe


def test_resolve_sidecar_python_falls_back_to_bundled_sibling(tmp_path, monkeypatch):
    """With no env var, derive the sidecar from the install layout.

    A GUI started from a menu shortcut, a PATH shim or a .desktop entry (ADR-0051)
    never runs the conda ``activate.d`` hook that exports TETHER_SIDECAR_PYTHON, so
    without this fallback idealization would fail on a correctly installed app.
    """
    monkeypatch.delenv("TETHER_SIDECAR_PYTHON", raising=False)
    exe = _fake_bundle(tmp_path, with_sidecar=True)
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "envs" / "tether"))
    assert resolve_sidecar_python(None) == exe


def test_env_var_wins_over_bundled_sibling(tmp_path, monkeypatch):
    """An explicit env var still overrides the install layout (dev/CI override)."""
    _fake_bundle(tmp_path, with_sidecar=True)
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "envs" / "tether"))
    override = tmp_path / "override.exe"
    override.write_text("")
    monkeypatch.setenv("TETHER_SIDECAR_PYTHON", str(override))
    assert resolve_sidecar_python(None) == override


def test_resolve_sidecar_python_unset_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("TETHER_SIDECAR_PYTHON", raising=False)
    # No sibling envs/sidecar: a development checkout, not a bundled install. Pinning
    # sys.prefix keeps this deterministic rather than depending on the ambient layout.
    _fake_bundle(tmp_path, with_sidecar=False)
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "envs" / "tether"))
    with pytest.raises(SidecarError, match="no sidecar interpreter"):
        resolve_sidecar_python(None)


def test_resolve_sidecar_python_missing_path_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("TETHER_SIDECAR_PYTHON", raising=False)
    with pytest.raises(SidecarError, match="does not exist"):
        resolve_sidecar_python(tmp_path / "nope.exe")


def test_run_vbfret_missing_smd_raises(tmp_path):
    # A real interpreter resolves; the missing SMD then fails before any launch.
    with pytest.raises(FileNotFoundError):
        run_vbfret(tmp_path / "absent.hdf5", sidecar_python=sys.executable)


def test_run_vbfret_timeout_becomes_sidecar_error(tmp_path, monkeypatch):
    import subprocess

    from tether.idealize import write_smd

    smd = tmp_path / "smd.hdf5"
    write_smd(smd, np.zeros((1, 4, 2)))

    # bytes stderr (TimeoutExpired can leave it un-decoded even under text=True).
    def _raise_timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="tmaven", timeout=1.0, stderr=b"boom")

    monkeypatch.setattr(subprocess, "run", _raise_timeout)
    with pytest.raises(SidecarError, match="timed out after"):
        run_vbfret(smd, sidecar_python=sys.executable, timeout=1.0)


# --------------------------------------------------------------------------- #
# run_vbconhmm / run_ebhmm named wrappers + the ebFRET dispatch entry
# --------------------------------------------------------------------------- #


def test_run_vbconhmm_wrapper_delegates(monkeypatch):
    import tether.idealize.driver as drv

    captured = {}

    def _fake(smd_path, **kwargs):
        captured["smd_path"] = smd_path
        captured.update(kwargs)
        return "sentinel"

    monkeypatch.setattr(drv, "run_vbfret", _fake)
    assert run_vbconhmm("in.hdf5", nstates=3, nrestarts=2, timeout=42.0) == "sentinel"
    assert captured["smd_path"] == "in.hdf5"
    assert captured["model_type"] == "vbconhmm"
    assert captured["nstates"] == 3
    assert captured["nrestarts"] == 2
    assert captured["timeout"] == 42.0


def test_run_ebhmm_wrapper_delegates(monkeypatch):
    import tether.idealize.driver as drv

    monkeypatch.setattr(drv, "run_vbfret", lambda smd_path, **kw: (smd_path, kw))
    smd, kw = run_ebhmm("s.hdf5", nstates=4, sidecar_python="py")
    assert smd == "s.hdf5"
    assert kw["model_type"] == "ebhmm"
    assert kw["nstates"] == 4
    assert kw["sidecar_python"] == "py"


def test_ebhmm_in_sidecar_dispatch():
    # ebFRET is dispatchable and maps to tMAVEN's run_ebhmm + its nstates pref key.
    assert _sidecar_runner._DISPATCH["ebhmm"] == ("run_ebhmm", "modeler.ebhmm.nstates")
    assert _sidecar_runner._DISPATCH["vbconhmm"][0] == "run_vbconhmm"


def test_vbgmm_in_sidecar_dispatch():
    # tMAVEN's plain vbGMM with a fixed number of states (#1076), not the model-selecting
    # ``vbgmm_vbhmm``: the requested number of states reaches tMAVEN through its own pref.
    assert _sidecar_runner._DISPATCH["vbgmm"] == ("run_vbgmm", "modeler.vbgmm.nstates")


# --------------------------------------------------------------------------- #
# _parse_status
# --------------------------------------------------------------------------- #


def test_parse_status_last_wins_and_ignores_noise():
    stdout = (
        "tmaven log line\n"
        + STATUS_PREFIX
        + '{"ok": false, "error": "first"}\n'
        + "more noise\n"
        + STATUS_PREFIX
        + '{"ok": true, "nmol": 4}\n'
    )
    status = _parse_status(stdout)
    assert status == {"ok": True, "nmol": 4}


def test_parse_status_none_when_absent():
    assert _parse_status("just logs\nno status here\n") is None


def test_parse_status_skips_malformed():
    stdout = STATUS_PREFIX + "{not json}\n"
    assert _parse_status(stdout) is None


# --------------------------------------------------------------------------- #
# _sidecar_runner.main argv handling (no tMAVEN import — the dispatch + arg
# checks run before ``from tmaven...``), so these guard the argv contract in CI.
# --------------------------------------------------------------------------- #


def test_runner_main_unknown_model_type(capsys, tmp_path):
    rc = _sidecar_runner.main(
        [
            "_sidecar_runner.py",
            str(tmp_path / "in.hdf5"),
            "dataset",
            "not_a_model",
            "2",
            str(tmp_path / "out.hdf5"),
        ]
    )
    assert rc == 1
    line = [
        ln
        for ln in capsys.readouterr().out.splitlines()
        if ln.startswith(_sidecar_runner.STATUS_PREFIX)
    ][-1]
    status = json.loads(line[len(_sidecar_runner.STATUS_PREFIX) :])
    assert status["ok"] is False
    assert "unknown model_type" in status["error"]


def test_runner_main_wrong_argc():
    # 3 positional args (after the script name) is neither 5 nor 6 -> usage error.
    assert _sidecar_runner.main(["_sidecar_runner.py", "a", "b", "c"]) == 2


# --------------------------------------------------------------------------- #
# Reproducible fits: the ``--seed`` contract (issue #311, ADR-0075)
# --------------------------------------------------------------------------- #


def test_runner_main_seed_flag_without_value_is_usage_error():
    assert _sidecar_runner.main(["_sidecar_runner.py", "--seed"]) == 2


def test_runner_main_forwards_seed_to_run(monkeypatch, capsys):
    captured = {}

    def _fake_run(*args, prefs):
        captured.update(args=args, prefs=prefs)
        return {"ok": True}

    monkeypatch.setattr(_sidecar_runner, "run", _fake_run)
    rc = _sidecar_runner.main(
        ["_sidecar_runner.py", "--seed", "7", "in.hdf5", "dataset", "ebhmm", "4", "out.hdf5"]
    )
    assert rc == 0
    assert captured["args"] == ("in.hdf5", "dataset", "ebhmm", 4, "out.hdf5", None, 7)
    assert captured["prefs"] is None


def test_runner_main_forwards_the_preferences_to_run(monkeypatch, capsys):
    captured = {}

    def _fake_run(*args, prefs):
        captured.update(args=args, prefs=prefs)
        return {"ok": True}

    monkeypatch.setattr(_sidecar_runner, "run", _fake_run)
    tail = ["in.hdf5", "dataset", "ebhmm", "4", "out.hdf5"]
    rc = _sidecar_runner.main(["x", "--seed", "7", "--prefs", '{"modeler.maxiters": 9}', *tail])
    assert rc == 0
    assert captured["args"] == ("in.hdf5", "dataset", "ebhmm", 4, "out.hdf5", None, 7)
    assert captured["prefs"] == {"modeler.maxiters": 9}
    assert _sidecar_runner.main(["x", "--prefs"]) == 2


class _Prefs(dict):
    """Preferences that keep the old value of a refused one, as tMAVEN's do."""

    def __setitem__(self, name, value):
        if name in self and type(value) is type(self[name]) and value != 0:
            super().__setitem__(name, value)


def test_a_preference_that_tmaven_does_not_take_fails_the_fit():
    maven = SimpleNamespace(prefs=_Prefs({"modeler.maxiters": 100, "modeler.clip_max": 2.0}))
    _sidecar_runner.set_prefs(maven, {"modeler.maxiters": 9, "modeler.clip_max": 3})
    assert maven.prefs == {"modeler.maxiters": 9, "modeler.clip_max": 3.0}
    for name, value in (("modeler.no", 1), ("modeler.maxiters", 0), ("modeler.maxiters", 1.5)):
        with pytest.raises(ValueError, match="tMAVEN"):
            _sidecar_runner.set_prefs(maven, {name: value})


def test_runner_main_without_seed_passes_none(monkeypatch, capsys):
    captured = {}

    def _fake_run(*args, prefs):
        captured.update(args=args, prefs=prefs)
        return {"ok": True}

    monkeypatch.setattr(_sidecar_runner, "run", _fake_run)
    rc = _sidecar_runner.main(
        ["_sidecar_runner.py", "in.hdf5", "dataset", "ebhmm", "4", "out.hdf5", "3"]
    )
    assert rc == 0
    assert captured["args"] == ("in.hdf5", "dataset", "ebhmm", 4, "out.hdf5", "3", None)


def _capture_sidecar_cmd(monkeypatch, tmp_path, **kwargs):
    """Run :func:`run_vbfret` against a fake launcher and return the argv it built."""
    import subprocess

    from tether.idealize import write_smd

    smd = tmp_path / "smd.hdf5"
    write_smd(smd, np.zeros((1, 4, 2)))
    seen = {}

    def _fake_run(cmd, **_kw):
        seen["cmd"] = cmd
        out = STATUS_PREFIX + '{"ok": false, "error": "stop here"}\n'
        return subprocess.CompletedProcess(cmd, 1, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    with pytest.raises(SidecarError, match="stop here"):
        run_vbfret(smd, sidecar_python=sys.executable, model_type="ebhmm", **kwargs)
    return seen["cmd"]


def test_run_vbfret_seed_reaches_the_sidecar_argv(monkeypatch, tmp_path):
    cmd = _capture_sidecar_cmd(monkeypatch, tmp_path, seed=11, nrestarts=2)
    # ``--seed N`` comes first, before the positional contract, which is unchanged.
    assert cmd[2:4] == ["--seed", "11"]
    assert cmd[4:] == [str(tmp_path / "smd.hdf5"), "dataset", "ebhmm", "2", cmd[8], "2"]


def test_run_vbfret_without_seed_keeps_the_old_argv(monkeypatch, tmp_path):
    cmd = _capture_sidecar_cmd(monkeypatch, tmp_path)
    assert "--seed" not in cmd
    assert cmd[2] == str(tmp_path / "smd.hdf5")


@pytest.mark.parametrize("bad", [-1, 1.5, 3.0, np.float64(3.0), True, np.bool_(True), "3"])
def test_run_vbfret_rejects_a_bad_seed_before_launch(tmp_path, bad):
    # ``3.0`` equals an integer but is not an integer type, so it is refused (issue #839).
    with pytest.raises(ValueError, match="seed must be a non-negative integer"):
        run_vbfret(tmp_path / "absent.hdf5", sidecar_python=sys.executable, seed=bad)


def test_run_vbfret_accepts_a_numpy_integer_seed(monkeypatch, tmp_path):
    cmd = _capture_sidecar_cmd(monkeypatch, tmp_path, seed=np.int64(3))
    assert cmd[2:4] == ["--seed", "3"]


def _draws_after_seeding(seed):
    """Seed both streams, then draw the way tMAVEN's ebFRET path does."""
    import numba

    @numba.njit(cache=False)
    def _numba_rand(n):
        out = np.empty(n)
        for i in range(n):
            out[i] = np.random.rand()
        return out

    _sidecar_runner.seed_random_streams(seed)
    compiled = _numba_rand(4)  # eb_outer_loop's restart means
    per_trace = []
    for _ in range(3):  # initialize_gmm: an argument-less reseed, then a draw
        np.random.seed()
        per_trace.append(np.random.rand())
    np.random.seed(666)  # clip_traces: an explicit seed passes through unchanged
    explicit = np.random.rand()
    return compiled, np.array(per_trace), explicit


def test_seed_random_streams_makes_both_streams_reproducible(monkeypatch):
    # The patch replaces ``np.random.seed`` in this process; monkeypatch restores it.
    monkeypatch.setattr(np.random, "seed", np.random.seed)
    a = _draws_after_seeding(5)
    b = _draws_after_seeding(5)
    c = _draws_after_seeding(6)

    np.testing.assert_array_equal(a[0], b[0])
    np.testing.assert_array_equal(a[1], b[1])
    assert not np.array_equal(a[0], c[0])
    assert not np.array_equal(a[1], c[1])
    # The argument-less reseeds give a different draw each time, as entropy would.
    assert len(set(a[1].tolist())) == 3
    # An explicit seed is honoured exactly.
    assert a[2] == b[2] == c[2] == np.random.RandomState(666).rand()


def test_seed_random_streams_rejects_a_negative_seed(monkeypatch):
    monkeypatch.setattr(np.random, "seed", np.random.seed)
    with pytest.raises(ValueError, match="non-negative"):
        _sidecar_runner.seed_random_streams(-1)


# --------------------------------------------------------------------------- #
# read_model against a REAL tMAVEN export (the 281-mol consensus VB-HMM
# reference model, Appendix D.2). LFS `large` tier — validates the reader and
# the full dwell pipeline against ground truth without running a (slow) fit.
# --------------------------------------------------------------------------- #

_MODEL_281 = Path(__file__).parent / "fixtures" / "large" / "model_281mol.hdf5"


@pytest.mark.large
def test_read_model_real_281mol_reference():
    if not _MODEL_281.exists() or _MODEL_281.stat().st_size < 1000:
        pytest.skip("LFS fixture model_281mol.hdf5 not materialised")
    model = read_model(_MODEL_281)
    # The reference is a 4-state consensus VB-HMM (PRD Appendix D.2).
    assert model.model_type == "vb Consensus HMM"
    assert model.nstates == 4
    # Means match the Appendix D.2 documented levels [0.110, 0.428, 0.755, 0.952].
    np.testing.assert_allclose(model.means, [0.110, 0.428, 0.755, 0.952], atol=2e-3)
    assert model.tmatrix.shape == (4, 4)
    # In this verbatim tMAVEN export, ``tmatrix`` holds transition counts (row sums in
    # the thousands) and ``norm_tmatrix`` is the same matrix normalized by row. A
    # reader that swaps the two members fails here (#736 IDZ-F2).
    assert (model.tmatrix.sum(axis=1) > 1000.0).all()
    np.testing.assert_allclose(model.norm_tmatrix.sum(axis=1), 1.0, atol=1e-9)
    np.testing.assert_allclose(
        model.norm_tmatrix, model.tmatrix / model.tmatrix.sum(axis=1, keepdims=True), atol=1e-12
    )
    assert model.idealized.shape == (281, 1700)
    assert model.elbo is not None and model.elbo > 0
    assert model.ran.size == 281

    # The Appendix-D.2 population members are read from the real export (PRD §10).
    assert model.rates.shape == (4, 4)
    assert model.pi.shape == (4,)
    assert model.frac.shape == (4,)
    # `frac` is the NORMALIZED state-population vector (sums to 1); `pi` is the
    # UNNORMALIZED initial-state Dirichlet posterior (sums to ~the trace count, 281),
    # NOT a probability vector — locking the semantics the docstrings describe.
    np.testing.assert_allclose(model.frac.sum(), 1.0, atol=1e-6)
    assert model.pi.sum() > 50.0
    np.testing.assert_allclose(model.pi.sum(), model.ran.size, rtol=0.1)
    assert model.priors is not None
    # tMAVEN's priors/ subgroup carries the conjugate hyperparameters.
    assert {"a_prior", "b_prior", "beta_prior", "mu_prior", "pi_prior", "tm_prior"} <= set(
        model.priors
    )

    # The idealized -> state -> dwell pipeline runs on the real idealized array.
    states = states_from_idealized(model.idealized, model.means)
    assert states.shape == (281, 1700)
    dwells = dwells_from_states(states[0], 0)
    assert dwells
    assert all(0 <= d.state < model.nstates for d in dwells)


def test_runner_main_accepts_optional_nrestarts(tmp_path):
    # With the optional 6th arg the argc check passes; we stop it before the
    # tMAVEN import by using an unknown model_type (fast, no sidecar needed).
    rc = _sidecar_runner.main(
        [
            "_sidecar_runner.py",
            str(tmp_path / "in.hdf5"),
            "dataset",
            "not_a_model",
            "2",
            str(tmp_path / "out.hdf5"),
            "1",
        ]
    )
    assert rc == 1  # reached run(), failed on model_type — not a usage error (2)
