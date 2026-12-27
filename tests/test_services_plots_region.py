# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The molecules behind a part of a composed plot, and the layers made from them (#662).

``tests/test_analysis_region.py`` checks the counts of each molecule. These tests check that
the service asks for them with the series, the model and the filters that the plot was drawn
with, and that a layer made from the answer draws exactly the molecules it names.
"""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("matplotlib")
h5py = pytest.importorskip("h5py")

from tether.analysis._store import record_reads, windowed_channels_with_factors  # noqa: E402
from tether.analysis.saved_selection import SavedSelection  # noqa: E402
from tether.services.plots import (  # noqa: E402
    ALL_MOLECULES,
    PLOTS,
    REGION_PLOTS,
    PlotSeries,
    compose_plot,
    plot_region,
    region_layer,
    region_molecules,
)

MODEL = "vbconhmm"
STALE, REJECTED = 1, 2
N, FRAMES = 6, 60
ALL = PlotSeries(ALL_MOLECULES, None)


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    """Six molecules that step between two states; one has a stale fit, one is rejected."""
    from _analysis_store import build_store_with_model

    states = np.array([[(j // (4 + i)) % 2 for j in range(FRAMES)] for i in range(N)])
    project, keys = build_store_with_model(
        tmp_path_factory.mktemp("region"),
        states,
        np.array([0.2, 0.8]),
        stale=[i == STALE for i in range(N)],
        rejected=[i == REJECTED for i in range(N)],
        model_name=MODEL,
    )
    return project.path, keys


def _compose(path, plot_id, series, **options):
    outcome = compose_plot(path, plot_id, series, model_name=MODEL, **options)
    assert outcome.drawn, outcome.missing
    return outcome


def _whole(plot_id):
    """A region that holds everything ``plot_id`` can draw."""
    return plot_region((-1e3, 1e3), None if REGION_PLOTS[plot_id][1] is None else (-1e3, 1e3))


def test_the_plots_with_regions_are_plots_of_the_registry() -> None:
    assert set(REGION_PLOTS) <= {spec.id for spec in PLOTS}


@pytest.mark.parametrize("plot_id", REGION_PLOTS)
def test_the_whole_plot_lists_the_molecules_it_was_drawn_from(store, plot_id) -> None:
    path, keys = store
    some = PlotSeries("some", SavedSelection("some", path, (keys[0], keys[STALE], keys[4])))
    fresh = replace_stale(some)
    series = [ALL, some, fresh]
    outcome = _compose(path, plot_id, series, include_rejected=True)
    listed = [region_molecules(path, outcome, index, _whole(plot_id)) for index in range(3)]
    for entry, found, record in zip(series, listed, outcome.molecules, strict=True):
        ids = {m.molecule_id for m in found.molecules} | {i for i, _ in found.others}
        assert ids == set(record.molecule_ids), entry.label
        assert found.total == sum(m.count for m in found.molecules) > 0
    needs_model = bool(outcome.staleness)
    # The stale fit is left out where the plot reads the fit, unless its series includes it.
    names = [{m.molecule_key for m in found.molecules} for found in listed]
    assert (keys[STALE] in names[1]) == (not needs_model)
    assert keys[STALE] in names[2]
    assert keys[REJECTED] in names[0]


def replace_stale(entry: PlotSeries) -> PlotSeries:
    return PlotSeries("with stale", entry.selection, include_stale=True)


def test_a_rejected_molecule_is_not_listed_when_the_plot_leaves_it_out(store) -> None:
    path, keys = store
    plot_id = "population_apparent_e_histogram"
    outcome = _compose(path, plot_id, [ALL])
    found = region_molecules(path, outcome, 0, _whole(plot_id))
    listed = {m.molecule_key for m in found.molecules}
    assert listed == set(keys) - {keys[REJECTED]}


def test_a_layer_draws_the_listed_molecules_and_another_one_the_rest(store) -> None:
    path, keys = store
    plot_id = "population_dwell_times"
    outcome = _compose(path, plot_id, [ALL])
    # The first molecules step every 4 or 7 frames: their dwells are the short ones.
    found = region_molecules(path, outcome, 0, plot_region((0, 6)))
    listed = {m.molecule_key for m in found.molecules}
    assert listed == {keys[0]}
    added = region_layer(path, ALL, found, "short")
    rest = region_layer(path, ALL, found, "not short", without=True)
    assert added.label == "short" and added.selection.molecule_keys == (keys[0],)
    again = _compose(path, plot_id, [ALL, added, rest])
    whole, short, others = (set(m.molecule_ids) for m in again.molecules)
    assert short == {m.molecule_id for m in found.molecules}
    assert not short & others and short | others == whole
    assert sum(r.n_dwells for _, r in again.results[1:]) == again.results[0][1].n_dwells


def test_a_layer_keeps_the_stale_choice_of_its_series(store) -> None:
    path, keys = store
    plot_id = "population_transition_density"
    source = PlotSeries("all", None, include_stale=True)
    outcome = _compose(path, plot_id, [source])
    found = region_molecules(path, outcome, 0, _whole(plot_id))
    added = region_layer(path, source, found, "all of it")
    assert added.include_stale and keys[STALE] in added.selection.molecule_keys
    again = _compose(path, plot_id, [added])
    assert set(again.molecules[0].molecule_ids) == set(outcome.molecules[0].molecule_ids)


def test_a_layer_with_no_molecule_or_with_one_too_many_is_refused(tmp_path) -> None:
    from _analysis_store import build_store_with_channels

    acceptor = np.full((3, 20), 200.0)
    acceptor[1:] = 800.0
    project, _keys = build_store_with_channels(tmp_path, 1000 - acceptor, acceptor)
    path, plot_id = project.path, "population_apparent_e_histogram"
    with h5py.File(path, "r+") as f:  # one key on two molecules: one at E 0.2, one at E 0.8
        table = f["molecules"]["table"][:]
        table["molecule_key"][1] = table["molecule_key"][0]
        f["molecules"]["table"][:] = table
    outcome = _compose(path, plot_id, [ALL])
    low = region_molecules(path, outcome, 0, plot_region((0.1, 0.3)))
    assert [m.row for m in low.molecules] == [0]
    with pytest.raises(ValueError, match="share a key"):
        region_layer(path, ALL, low, "low")
    with pytest.raises(ValueError, match="share a key"):
        region_layer(path, ALL, low, "not low", without=True)
    whole = region_molecules(path, outcome, 0, _whole(plot_id))
    assert region_layer(path, ALL, whole, "whole").selection.molecule_keys
    with pytest.raises(ValueError, match="no molecules"):
        region_layer(path, ALL, whole, "nothing", without=True)


def test_a_project_that_changed_gives_none(tmp_path) -> None:
    from _analysis_store import build_store_with_channels

    signal = np.full((2, 20), 500.0)
    project, keys = build_store_with_channels(tmp_path, signal, signal)
    plot_id = "population_apparent_e_histogram"
    outcome = _compose(project.path, plot_id, [ALL])
    project.reject(keys[0])
    assert region_molecules(project.path, outcome, 0, _whole(plot_id)) is None


def _set_windows(path, *windows) -> None:
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["analysis_window"][:] = windows
        f["molecules"]["table"][:] = table


@pytest.mark.parametrize(
    ("plot_id", "density"),
    [
        ("population_apparent_e_histogram", False),
        ("population_apparent_e_histogram_ci", True),
        ("population_time_signal_histogram2d", False),
    ],
)
def test_two_molecules_that_trade_their_data_give_none(tmp_path, plot_id, density) -> None:
    """The pooled counts and the molecules stay the same, and each bin is of another one."""
    from _analysis_store import build_store_with_channels

    acceptor = np.full((2, 40), 200.0)
    acceptor[0, 20:] = acceptor[1, :20] = 800.0
    project, _keys = build_store_with_channels(
        tmp_path, 1000 - acceptor, acceptor, windows=[(0, 20), (0, 20)]
    )
    path = project.path
    outcome = _compose(path, plot_id, [ALL], settings={"density": density})
    low = plot_region(*reversed([(0.1, 0.3), (0, 99)][: 1 + ("2d" in plot_id)]))
    assert [m.row for m in region_molecules(path, outcome, 0, low).molecules] == [0]
    _set_windows(path, (20, 40), (20, 40))
    again = _compose(path, plot_id, [ALL], settings={"density": density})
    np.testing.assert_array_equal(_counts(again), _counts(outcome))
    assert again.molecules[0].molecule_ids == outcome.molecules[0].molecule_ids
    assert region_molecules(path, outcome, 0, low) is None
    assert [m.row for m in region_molecules(path, again, 0, low).molecules] == [1]


def _counts(outcome) -> np.ndarray:
    result = outcome.results[0][1]
    return getattr(result, "histogram", result).counts


def test_a_density_with_fewer_frames_in_range_gives_none(tmp_path) -> None:
    """As many frames read, and the same density, from one frame fewer in the plot."""
    from _analysis_store import build_store_with_channels

    e = np.array([[0.2, 0.2, 1.5, 1.5]])
    project, _keys = build_store_with_channels(tmp_path, 1000 * (1 - e), 1000 * e, windows=[(0, 3)])
    path, plot_id = project.path, "population_apparent_e_histogram"
    outcome = _compose(path, plot_id, [ALL], settings={"density": True})
    assert region_molecules(path, outcome, 0, _whole(plot_id)).total == 2
    _set_windows(path, (1, 4))
    again = _compose(path, plot_id, [ALL], settings={"density": True})
    np.testing.assert_allclose(_counts(again), _counts(outcome))
    assert again.results[0][1].n_samples == outcome.results[0][1].n_samples
    assert region_molecules(path, outcome, 0, _whole(plot_id)) is None


def test_new_state_levels_or_factors_with_the_same_counts_give_none(tmp_path) -> None:
    """The levels of the states and the correction factors are part of what a plot reads."""
    from _analysis_store import build_store_with_model

    states = np.array([[(j // 5) % 2 for j in range(40)]] * 2)
    means = np.array([0.2, 0.8])
    project, _keys = build_store_with_model(tmp_path, states, means, model_name=MODEL)
    path, tdp = project.path, "population_transition_density"
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"], table["gamma"] = 0.0, (1.0, 1.2)
        table["correction_method"] = b"corrected"
        f["molecules"]["table"][:] = table
    outcome = _compose(path, tdp, [ALL])
    assert region_molecules(path, outcome, 0, _whole(tdp)).total > 0
    with record_reads() as before:
        windowed_channels_with_factors(path, None, "corrected", False)
    with h5py.File(path, "r+") as f:
        f["idealization"][MODEL]["mean"][...] = means + 1e-6  # the same bins
        table = f["molecules"]["table"][:]
        table["gamma"] = (1.2, 1.0)
        f["molecules"]["table"][:] = table
    np.testing.assert_array_equal(_counts(_compose(path, tdp, [ALL])), _counts(outcome))
    assert region_molecules(path, outcome, 0, _whole(tdp)) is None
    with record_reads() as after:
        windowed_channels_with_factors(path, None, "corrected", False)
    assert after.molecule_ids == before.molecule_ids and after.fingerprint != before.fingerprint


@pytest.mark.parametrize("plot_id", REGION_PLOTS)
def test_a_series_of_keys_that_can_be_read_once_is_listed(store, plot_id) -> None:
    path, keys = store
    outcome = _compose(path, plot_id, [PlotSeries("once", iter(keys[3:]))])
    found = region_molecules(path, outcome, 0, _whole(plot_id))
    assert {m.molecule_key for m in found.molecules} == set(keys[3:])


def test_a_plot_without_regions_is_refused(store) -> None:
    path, _keys = store
    outcome = _compose(path, "population_cross_correlation", [ALL])
    with pytest.raises(ValueError, match="no part to select"):
        region_molecules(path, outcome, 0, plot_region((0, 1)))
    empty = compose_plot(path, "population_apparent_e_histogram", [], model_name=MODEL)
    with pytest.raises(ValueError, match="no part to select"):
        region_molecules(path, empty, 0, plot_region((0, 1)))
