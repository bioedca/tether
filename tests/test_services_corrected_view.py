# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Qt-free side of the apparent/corrected E toggle (#362).

* which correction states allow the corrected view (from CALIBRATION_APPROVED on, while the
  approval holds, PRD §7.2 and ADR-0136), and why each other state refuses it;
* which stored factors a molecule's corrected E applies, and that a withheld or non-physical
  factor leaves the molecule in apparent E rather than drawing a NaN or a substitute;
* the population histogram in corrected E: each molecule pooled with its own α and γ, a
  molecule with no valid correction left out and counted, never mixed in as apparent E;
* the plot registry refusing corrected E where it is not allowed, rather than drawing
  apparent E in its place.
"""

from __future__ import annotations

import numpy as np
import pytest

from tether.project.correct import (
    METHOD_APPARENT_TOGGLE,
    METHOD_APPARENT_UNAVAILABLE,
    METHOD_CORRECTED,
    METHOD_MANUAL,
    applied_factors,
)
from tether.project.correction_states import APPROVAL_IN_FORCE, CorrectionState
from tether.services.corrections import corrected_view_refusal

pytest.importorskip("h5py")

N_FRAMES = 30
ALPHA = [0.1, 0.05, float("nan"), 0.1]
GAMMA = [1.2, 0.8, 1.0, 0.0]
METHODS = [METHOD_CORRECTED, METHOD_MANUAL, METHOD_APPARENT_UNAVAILABLE, METHOD_CORRECTED]
#: The two molecules whose factors are valid; the last two have a NaN α and a γ of 0.
VALID = 2


# --- the states ---------------------------------------------------------------


@pytest.mark.parametrize("state", list(CorrectionState))
def test_the_corrected_view_follows_the_approval(state) -> None:
    refusal = corrected_view_refusal(state.value)
    if state in APPROVAL_IN_FORCE:
        assert refusal is None
    else:
        assert refusal is not None
        assert state.value in refusal
        assert "apparent E stays available" in refusal


def test_the_approval_is_in_force_from_calibration_approved_on_and_not_when_stale() -> None:
    assert {s.value for s in APPROVAL_IN_FORCE} == {
        "CALIBRATION_APPROVED",
        "CORRECTED_REVIEW",
        "ANALYSIS_READY",
    }
    assert corrected_view_refusal("CALIBRATION_STALE") is not None


# --- the factors --------------------------------------------------------------


@pytest.mark.parametrize("method", [METHOD_CORRECTED, METHOD_MANUAL])
def test_a_corrected_molecule_applies_its_own_factors(method) -> None:
    assert applied_factors(0.1, 1.2, method) == (0.1, 1.2)
    assert applied_factors(np.float32(0.0), np.float64(1.0), method) == (0.0, 1.0)


@pytest.mark.parametrize(
    ("alpha", "gamma", "method"),
    [
        (0.1, 1.2, METHOD_APPARENT_UNAVAILABLE),
        (0.1, 1.2, METHOD_APPARENT_TOGGLE),
        (0.1, 1.2, ""),
        (float("nan"), 1.2, METHOD_CORRECTED),
        (0.1, float("nan"), METHOD_CORRECTED),
        (0.1, 0.0, METHOD_CORRECTED),
        (0.1, -0.5, METHOD_MANUAL),
        (float("inf"), 1.2, METHOD_CORRECTED),
        (0.1, float("inf"), METHOD_MANUAL),
    ],
)
def test_no_valid_correction_leaves_the_molecule_in_apparent_e(alpha, gamma, method) -> None:
    assert applied_factors(alpha, gamma, method) is None


def _store(tmp_path, *, alpha=ALPHA, gamma=GAMMA, methods=METHODS, rejected=None):
    """A four-molecule store with the applied α, γ and correction method above."""
    import h5py

    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(11)
    donor = rng.uniform(300.0, 700.0, size=(len(alpha), N_FRAMES))
    acceptor = rng.uniform(300.0, 700.0, size=(len(alpha), N_FRAMES))
    project, keys = build_store_with_channels(
        tmp_path, donor, acceptor, name="view.tether", rejected=rejected
    )
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"] = alpha
        table["gamma"] = gamma
        table["correction_method"] = methods
        f["molecules"]["table"][:] = table
        f["settings"].create_group("leakage").attrs["alpha"] = 0.1
        f["settings"].create_group("gamma").attrs["gamma"] = 1.1
    return project, keys, donor, acceptor


def _approve(project) -> None:
    from tether.project import correction_states as cs

    project.acquire_lock()
    try:
        cs.send_event(
            project, "approve", cs.Actor.person("curator"), gamma=1.1, factor_version="f1"
        )
    finally:
        project.release_lock()
    assert cs.read_correction_state(project.path).state is CorrectionState.CALIBRATION_APPROVED


def test_curation_traces_and_the_factor_read_carry_each_row_s_correction(tmp_path) -> None:
    from tether.services.curation import correction_factors, curation_traces

    project, keys, _, _ = _store(tmp_path)
    expected = [(0.1, 1.2), (0.05, 0.8), None, None]
    assert [t.correction for t in curation_traces(project.path)] == expected
    assert correction_factors(project.path) == tuple(zip(keys, expected, strict=True))


# --- the population histogram ---------------------------------------------------


def test_the_corrected_histogram_pools_each_molecule_with_its_own_factors(tmp_path) -> None:
    from tether.analysis.histogram import apparent_e_histogram, population_apparent_e_histogram
    from tether.fret.efficiency import corrected_fret

    project, _keys, donor, acceptor = _store(tmp_path)
    hist = population_apparent_e_histogram(project, efficiency="corrected", density=False)

    pooled = np.concatenate(
        [
            corrected_fret(donor[i], acceptor[i], alpha=ALPHA[i], gamma=GAMMA[i])
            for i in range(VALID)
        ]
    )
    reference = apparent_e_histogram(pooled, density=False)
    np.testing.assert_array_equal(hist.counts, reference.counts)
    assert hist.efficiency == "corrected"
    assert hist.n_molecules == VALID
    assert hist.n_uncorrected == len(ALPHA) - VALID


def test_the_apparent_histogram_is_unchanged_and_counts_no_molecule_out(tmp_path) -> None:
    from tether.analysis.histogram import apparent_e_histogram, population_apparent_e_histogram
    from tether.fret.efficiency import apparent_fret

    project, _keys, donor, acceptor = _store(tmp_path)
    hist = population_apparent_e_histogram(project, density=False)

    pooled = np.concatenate([apparent_fret(donor[i], acceptor[i]) for i in range(len(ALPHA))])
    np.testing.assert_array_equal(hist.counts, apparent_e_histogram(pooled, density=False).counts)
    assert hist.efficiency == "apparent"
    assert hist.n_molecules == len(ALPHA)
    assert hist.n_uncorrected == 0


def test_the_bootstrap_histogram_takes_the_same_choice(tmp_path) -> None:
    from tether.analysis.histogram import (
        population_apparent_e_histogram,
        population_apparent_e_histogram_ci,
    )

    project, _keys, _, _ = _store(tmp_path)
    ci = population_apparent_e_histogram_ci(project, efficiency="corrected", n_resamples=20)
    plain = population_apparent_e_histogram(project, efficiency="corrected")
    assert ci.histogram.efficiency == "corrected"
    assert ci.histogram.n_uncorrected == len(ALPHA) - VALID
    np.testing.assert_array_equal(ci.histogram.counts, plain.counts)


def test_an_unknown_efficiency_is_refused(tmp_path) -> None:
    from tether.analysis.histogram import population_apparent_e_histogram

    project, _keys, _, _ = _store(tmp_path)
    with pytest.raises(ValueError, match="efficiency"):
        population_apparent_e_histogram(project, efficiency="accurate")


@pytest.mark.parametrize(
    "histogram_fn", ["population_apparent_e_histogram", "population_apparent_e_histogram_ci"]
)
def test_a_corrected_histogram_refuses_raw_intensities(tmp_path, histogram_fn) -> None:
    # corrected_fret is defined on background-subtracted intensities, never on the raw layer.
    import tether.analysis.histogram as histogram

    build = getattr(histogram, histogram_fn)
    project, _keys, _, _ = _store(tmp_path)
    with pytest.raises(ValueError, match="background-subtracted"):
        build(project, efficiency="corrected", intensity_quantity="raw")
    raw = build(project, intensity_quantity="raw")
    assert getattr(raw, "histogram", raw).efficiency == "apparent"


def test_a_corrected_histogram_with_no_valid_correction_counts_every_molecule_out(
    tmp_path,
) -> None:
    from tether.analysis.histogram import population_apparent_e_histogram

    n = len(ALPHA)
    project, _keys, _, _ = _store(
        tmp_path, methods=[METHOD_APPARENT_UNAVAILABLE] * n, alpha=[float("nan")] * n
    )
    hist = population_apparent_e_histogram(project, efficiency="corrected", density=False)
    assert hist.n_molecules == 0
    assert hist.n_uncorrected == n
    assert not np.asarray(hist.counts).any()


# --- the plot registry ----------------------------------------------------------


def _series():
    from tether.services.plots import ALL_MOLECULES, PlotSeries

    return [PlotSeries(ALL_MOLECULES, None)]


def test_the_registry_marks_the_efficiency_histograms() -> None:
    from tether.services.plots import EFFICIENCIES, EFFICIENCY_PLOTS, PLOTS

    assert EFFICIENCIES == ("apparent", "corrected")
    assert {
        "population_apparent_e_histogram",
        "population_apparent_e_histogram_ci",
    } == EFFICIENCY_PLOTS
    assert {spec.id for spec in PLOTS if spec.efficiency_choice} == EFFICIENCY_PLOTS


def test_corrected_e_is_refused_before_the_approval_and_nothing_is_drawn(tmp_path) -> None:
    from tether.services.plots import compose_plot

    project, _keys, _, _ = _store(tmp_path)
    outcome = compose_plot(
        project.path, "population_apparent_e_histogram", _series(), efficiency="corrected"
    )
    assert outcome.figure is None
    assert "GAMMA_REVIEW" in outcome.missing
    assert "corrected E needs an approved correction" in outcome.missing


def test_corrected_e_is_refused_for_a_plot_that_pools_apparent_e_only(tmp_path) -> None:
    from tether.services.plots import compose_plot

    project, _keys, _, _ = _store(tmp_path)
    _approve(project)
    outcome = compose_plot(
        project.path, "per_condition_apparent_e_histograms", _series(), efficiency="corrected"
    )
    assert outcome.figure is None
    assert "apparent E only" in outcome.missing


def test_an_unknown_efficiency_is_refused_by_the_registry(tmp_path) -> None:
    from tether.services.plots import compose_plot

    project, _keys, _, _ = _store(tmp_path)
    with pytest.raises(ValueError, match="efficiency"):
        compose_plot(project.path, "population_apparent_e_histogram", _series(), efficiency="x")


def test_an_approved_project_draws_the_corrected_histogram_and_names_it(tmp_path) -> None:
    from tether.services.plots import compose_plot

    project, _keys, _, _ = _store(tmp_path)
    _approve(project)
    outcome = compose_plot(
        project.path, "population_apparent_e_histogram", _series(), efficiency="corrected"
    )
    assert outcome.missing is None, outcome.missing
    (ax,) = outcome.figure.axes
    assert ax.get_xlabel() == "Corrected FRET efficiency $E$"
    texts = [t.get_text() for t in ax.texts]
    assert any("2 molecules without a valid correction left out" in t for t in texts), texts

    apparent = compose_plot(project.path, "population_apparent_e_histogram", _series())
    assert apparent.figure.axes[0].get_xlabel() == "Apparent FRET efficiency $E$"
    apparent_texts = [t.get_text() for t in apparent.figure.axes[0].texts]
    assert apparent_texts and not any("without a valid correction" in t for t in apparent_texts)


def test_an_unreadable_correction_state_refuses_corrected_e_with_the_reason(tmp_path) -> None:
    from tether.services.plots import compose_plot

    missing = tmp_path / "gone.tether"
    outcome = compose_plot(
        missing, "population_apparent_e_histogram", _series(), efficiency="corrected"
    )
    assert outcome.figure is None
    assert "the correction state could not be read" in outcome.missing
