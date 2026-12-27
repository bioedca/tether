# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The molecules behind a part of a plot (#662), with no Qt.

The oracle counts each molecule alone: the population function is called again with that one
molecule, so its share of a region is what the plot itself would count of it there.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import replace

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")

from tether.analysis import (  # noqa: E402
    PlotChangedError,
    PlotRegion,
    molecules_in_region,
    population_apparent_e_histogram,
    population_apparent_e_histogram_ci,
    population_dwell_times,
    population_time_signal_histogram2d,
    population_transition_density,
)
from tether.analysis._store import record_reads  # noqa: E402

MODEL = "vbconhmm"
MEANS = np.array([0.2, 0.55, 0.85])
N, FRAMES = 6, 90
DT = 0.1


@pytest.fixture(scope="module")
def noisy(tmp_path_factory):
    """Noisy E, some of it outside the plots, with a different window for each molecule."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(662)
    e = rng.normal(0.5, 0.35, (N, FRAMES))
    e[2, 20:25] = np.nan  # no signal: no finite E
    donor, acceptor = 1000 * (1 - e), 1000 * e
    donor[np.isnan(e)] = acceptor[np.isnan(e)] = 0.0
    windows = [(3 * i, FRAMES - 5 * i) for i in range(N)]
    project, keys = build_store_with_channels(
        tmp_path_factory.mktemp("noisy"), donor, acceptor, windows=windows
    )
    return project.path, keys


@pytest.fixture(scope="module")
def fitted(tmp_path_factory):
    """A three-state model with a gap inside a path, a constant path, and offset windows."""
    from _analysis_store import build_store_with_model
    from tether.idealize import NO_STATE

    rng = np.random.default_rng(7)
    states = np.array([np.repeat(rng.integers(0, 3, FRAMES), 5)[:FRAMES] for _ in range(N)])
    for i in range(N):
        states[i, : 2 * i] = NO_STATE
    states[1, 40:43] = NO_STATE
    states[5, 10:] = 1
    project, keys = build_store_with_model(
        tmp_path_factory.mktemp("fitted"), states, MEANS, model_name=MODEL
    )
    return project.path, keys, states


def _covered(edges, low, high) -> slice:
    first, stop = np.searchsorted(edges, [low, high])
    assert edges[first] == low and edges[stop] == high  # the region is whole bins
    return slice(first, stop)


def _frames(molecule) -> list[int]:
    return [f for start, stop in molecule.events for f in range(start, stop)]


@pytest.mark.parametrize("density", [False, True])
@pytest.mark.parametrize("x", [(0.31, 0.42), (-0.25, 1.25), (0.5, 0.5), (1.2, 9.0)])
def test_a_range_of_e_lists_each_molecule_with_its_frames(noisy, x, density) -> None:
    path, keys = noisy
    result = population_apparent_e_histogram(path, density=density)
    found = molecules_in_region(path, result, PlotRegion(x))
    bins = _covered(result.bin_edges, *found.region.x)
    alone = {
        key: population_apparent_e_histogram(path, molecule_keys=[key], density=False).counts[bins]
        for key in keys
    }
    assert {m.molecule_key: m.count for m in found.molecules} == {
        key: counts.sum() for key, counts in alone.items() if counts.sum()
    }
    assert {key for _, key in found.others} == {k for k, c in alone.items() if not c.sum()}
    pooled = population_apparent_e_histogram(path, density=False).counts[bins].sum()
    assert found.total == sum(m.count for m in found.molecules) == pooled > 0
    assert found.unit == "frame"
    counts = [m.count for m in found.molecules]
    assert counts == sorted(counts, reverse=True)
    # The region touches the given range and nothing past the bins at its ends.
    width = result.bin_edges[1] - result.bin_edges[0]
    assert found.region.x[0] <= max(x[0], -0.25) < found.region.x[0] + width + 1e-9
    # A region of whole bins is itself.
    assert molecules_in_region(path, result, found.region) == found


def test_the_events_are_the_frames_of_the_stored_trace(noisy) -> None:
    from tether.fret.efficiency import apparent_fret
    from tether.imaging.extract import read_traces

    path, keys = noisy
    result = population_apparent_e_histogram(path)
    found = molecules_in_region(path, result, PlotRegion((0.3, 0.6)))
    traces = read_traces(path)
    for m in found.molecules:
        i = keys.index(m.molecule_key)
        e = apparent_fret(traces["donor_corrected"][i], traces["acceptor_corrected"][i])
        window = np.zeros(FRAMES, dtype=bool)
        window[3 * i : FRAMES - 5 * i] = True
        low, high = found.region.x
        inside = window & (np.nan_to_num(e, nan=-9) >= low) & (np.nan_to_num(e, nan=-9) < high)
        assert _frames(m) == np.flatnonzero(inside).tolist()
        assert m.count == len(_frames(m))


def test_the_bootstrap_histogram_has_the_regions_of_its_histogram(noisy) -> None:
    path, _ = noisy
    band = population_apparent_e_histogram_ci(path, n_resamples=20)
    region = PlotRegion((0.3, 0.6))
    assert molecules_in_region(path, band, region) == molecules_in_region(
        path, band.histogram, region
    )


@pytest.mark.parametrize("density", [False, True])
def test_a_rectangle_of_the_heatmap_lists_its_frames(noisy, density) -> None:
    path, keys = noisy
    options = {"time_bins": 50, "time_dt": DT}
    result = population_time_signal_histogram2d(path, density=density, **options)
    found = molecules_in_region(path, result, PlotRegion((1.23, 3.0), (0.2, 0.5)))
    columns = _covered(result.time_edges, *found.region.x)
    bins = _covered(result.signal_edges, *found.region.y)
    assert (columns.start, columns.stop) == (12, 30)
    for key in keys:
        alone = population_time_signal_histogram2d(path, molecule_keys=[key], **options)
        listed = sum(m.count for m in found.molecules if m.molecule_key == key)
        assert listed == alone.counts[columns, bins].sum()
    # A column counts from the start of each molecule's window; an event, from its trace.
    for m in found.molecules:
        start = 3 * keys.index(m.molecule_key)
        assert min(_frames(m)) >= start + 12 and max(_frames(m)) < start + 30


@pytest.mark.parametrize("nskip", [1, 2, 3])
@pytest.mark.parametrize("density", [False, True])
def test_a_rectangle_of_the_tdp_lists_its_transitions(fitted, density, nskip) -> None:
    path, keys, states = fitted
    result = population_transition_density(path, MODEL, density=density, nskip=nskip)
    region = PlotRegion((0.15, 0.25), (0.8, 0.9))  # from state 0 to state 2
    found = molecules_in_region(path, result, region, model_name=MODEL)
    before = _covered(result.signal_edges, *found.region.x)
    after = _covered(result.signal_edges, *found.region.y)
    for key in keys:
        alone = population_transition_density(path, MODEL, molecule_keys=[key], nskip=nskip)
        listed = sum(m.count for m in found.molecules if m.molecule_key == key)
        assert listed == alone.counts[before, after].sum()
    assert found.unit == "transition" and found.total > 0
    for m in found.molecules:
        path_of = states[keys.index(m.molecule_key)]
        assert len(m.events) == m.count
        for start, stop in m.events:
            assert stop == start + nskip + 1  # to the frame whose state is the one after
            assert (path_of[start], path_of[start + 1]) == (0, 2)


def test_a_range_of_dwell_times_lists_its_dwells(fitted) -> None:
    path, keys, states = fitted
    result = population_dwell_times(path, MODEL, state=1, dt=DT)[1]
    longest = result.dwell_lengths.max() * DT
    everything = molecules_in_region(path, result, PlotRegion((0, longest)), model_name=MODEL)
    assert everything.total == result.n_dwells
    assert len(everything.molecules) == result.n_molecules
    found = molecules_in_region(path, result, PlotRegion((0.95, 1.5)), model_name=MODEL)
    assert found.region.x == pytest.approx((1.0, 1.5))
    lengths = result.dwell_lengths
    assert found.total == ((lengths >= 10) & (lengths <= 15)).sum() > 0
    for m in found.molecules:
        path_of = states[keys.index(m.molecule_key)]
        for start, stop in m.events:
            inside = path_of[start:stop]
            assert set(inside.tolist()) <= {1, -1}  # one state, over a gap in the path
            assert 10 <= (inside == 1).sum() <= 15
            assert path_of[start - 1] != 1 and path_of[stop] != 1


def test_a_state_of_one_frame_is_marked_to_the_frame_the_plot_reads(tmp_path) -> None:
    """The plot takes the state after a change two frames on, past a visit of one frame."""
    from _analysis_store import build_store_with_model

    states = np.array([[0, 0, 0, 1, 0, 0, 0, 0]])
    project, _ = build_store_with_model(tmp_path, states, np.array([0.2, 0.8]), model_name=MODEL)
    result = population_transition_density(project, MODEL)
    assert result.nskip == 2
    same = PlotRegion((0.15, 0.25), (0.15, 0.25))
    found = molecules_in_region(project, result, same, model_name=MODEL)
    events = found.molecules[0].events
    assert (2, 5) in events and all(states[0][[a, b - 1]].tolist() == [0, 0] for a, b in events)


def test_a_dwell_time_is_a_whole_frame_only_up_to_float_rounding(fitted) -> None:
    path, _, _ = fitted
    result = population_dwell_times(path, MODEL, state=1, dt=DT)[1]
    n = int(result.dwell_lengths.min())
    typed = float(f"{n * DT:.1f}")  # such as 0.3, which is not 3 * 0.1
    for x, listed in (((0, typed), True), ((typed, typed), True), ((0, typed - 1e-9), False)):
        found = molecules_in_region(path, result, PlotRegion(x), model_name=MODEL)
        assert bool(found.total) is listed
    three = replace(result, dt=0.1, dwell_lengths=result.dwell_lengths)
    assert 3 * 0.1 != 0.3
    found = molecules_in_region(path, three, PlotRegion((0.3, 0.3)), model_name=MODEL)
    assert found.region.x == (3 * 0.1, 3 * 0.1)


def test_the_first_dwells_are_listed_when_the_plot_counts_them(fitted) -> None:
    path, keys, _ = fitted
    more = 0
    for state in range(3):
        region = PlotRegion((0, FRAMES))
        without = population_dwell_times(path, MODEL, state=state)[state]
        result = population_dwell_times(path, MODEL, state=state, include_first=True)[state]
        found = molecules_in_region(path, result, region, model_name=MODEL, include_first=True)
        alone = {
            key: population_dwell_times(
                path, MODEL, molecule_keys=[key], state=state, include_first=True
            )[state].n_dwells
            for key in keys
        }
        assert {m.molecule_key: m.count for m in found.molecules} == {
            key: count for key, count in alone.items() if count
        }
        assert found.total == result.n_dwells
        more += result.n_dwells - without.n_dwells
        # The first dwell of a molecule starts where its path does.
        starts = {m.row: m.events[0][0] for m in found.molecules}
        firsts = [row for row, start in starts.items() if start == 2 * row]
        assert len(firsts) == result.n_dwells - without.n_dwells
    assert more > 0


def test_a_histogram_of_the_raw_intensities_is_read_from_them(tmp_path) -> None:
    """The two layers have the same pooled counts, from the opposite molecules."""
    from _analysis_store import build_store_with_channels

    acceptor = np.outer([200.0, 800.0], np.ones(20))
    project, keys = build_store_with_channels(tmp_path, 1000 - acceptor, acceptor)
    with h5py.File(project.path, "r+") as f:
        traces = f["traces"]
        for channel in ("donor", "acceptor"):
            raw = traces[f"{channel}_corrected"][:][::-1]
            if f"{channel}_raw" in traces:
                del traces[f"{channel}_raw"]
            traces[f"{channel}_raw"] = raw
    low = (0.15, 0.25)
    for draw, region in (
        (population_apparent_e_histogram, PlotRegion(low)),
        (population_time_signal_histogram2d, PlotRegion((0, 1e9), low)),
    ):
        for quantity, key in (("corrected", keys[0]), ("raw", keys[1])):
            result = draw(project, intensity_quantity=quantity)
            found = molecules_in_region(project, result, region, intensity_quantity=quantity)
            assert [m.molecule_key for m in found.molecules] == [key]


def test_a_range_that_ends_where_the_plot_starts_is_empty(noisy) -> None:
    """An upper end on an edge does not take the bin that starts there, nor the first bin."""
    path, _ = noisy
    result = population_apparent_e_histogram(path, bins=5, value_range=(0.5, 1.0))
    assert molecules_in_region(path, result, PlotRegion((0.5, 0.5))).total > 0
    assert molecules_in_region(path, result, PlotRegion((-1.0, 0.5))).total == 0
    heatmap = population_time_signal_histogram2d(path, signal_bins=5, signal_range=(0.5, 1.0))
    everything = (-1e9, 1e9)
    start = heatmap.time_edges[0]
    assert molecules_in_region(path, heatmap, PlotRegion((start, start), everything)).total > 0
    for region in (PlotRegion((-5, start), everything), PlotRegion(everything, (-5, 0.5))):
        assert molecules_in_region(path, heatmap, region).total == 0


def test_a_region_with_no_data_lists_no_molecule(noisy, fitted) -> None:
    path, keys = noisy
    result = population_apparent_e_histogram(path)
    found = molecules_in_region(path, result, PlotRegion((2.0, 3.0)))
    assert (found.total, found.molecules) == (0, ())
    assert [key for _, key in found.others] == keys
    dwells = population_dwell_times(fitted[0], MODEL, state=1)[1]
    # No whole number of frames is between the two.
    assert not molecules_in_region(
        fitted[0], dwells, PlotRegion((5.2, 5.8)), model_name=MODEL
    ).molecules


def test_the_filters_and_the_corrected_e_of_the_plot_are_kept(tmp_path) -> None:
    from _analysis_store import build_store_with_channels

    donor = np.full((4, 20), 500.0)
    acceptor = np.tile(np.linspace(100, 900, 20), (4, 1))
    project, keys = build_store_with_channels(
        tmp_path, donor, acceptor, rejected=[False, True, False, False]
    )
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"][:], table["gamma"][:] = 0.1, 1.5
        table["correction_method"][:3] = b"corrected"
        table["correction_method"][3] = b"none"
        f["molecules"]["table"][:] = table
    result = population_apparent_e_histogram(project, efficiency="corrected", bins=20)
    assert result.n_uncorrected == 1
    found = molecules_in_region(project, result, PlotRegion((-0.25, 1.25)))
    assert [m.molecule_key for m in found.molecules] == [keys[0], keys[2]]
    assert found.others == ()  # the uncorrected molecule is not in the plot at all
    everyone = population_apparent_e_histogram(
        project, include_rejected=True, molecule_keys=keys[:2]
    )
    found = molecules_in_region(
        project,
        everyone,
        PlotRegion((-0.25, 1.25)),
        include_rejected=True,
        molecule_keys=iter(keys[:2]),
    )
    assert [m.molecule_key for m in found.molecules] == keys[:2]


def test_two_molecules_of_one_key_are_two_entries(tmp_path) -> None:
    from _analysis_store import build_store_with_channels, to_str

    donor = np.full((3, 20), 500.0)
    acceptor = np.outer([500.0, 100.0, 500.0], np.ones(20))
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["molecule_key"][1] = table["molecule_key"][0]
        ids = [to_str(m) for m in table["molecule_id"]]
        f["molecules"]["table"][:] = table
    result = population_apparent_e_histogram(project)
    found = molecules_in_region(project, result, PlotRegion((0.45, 0.55)))
    assert [(m.row, m.molecule_id) for m in found.molecules] == [(0, ids[0]), (2, ids[2])]
    assert [molecule_id for molecule_id, _ in found.others] == [ids[1]]


def test_a_project_that_changed_is_refused(tmp_path) -> None:
    from _analysis_store import build_store_with_model, to_str

    states = np.array([[(j // (4 + i)) % 2 for j in range(40)] for i in range(3)])
    project, _ = build_store_with_model(tmp_path, states, np.array([0.2, 0.8]), model_name=MODEL)
    everywhere = PlotRegion((-9, 99), (-9, 99))
    results = [
        population_apparent_e_histogram(project),
        population_time_signal_histogram2d(project),
        population_transition_density(project, MODEL),
        population_dwell_times(project, MODEL, state=0)[0],
    ]
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        ids = [to_str(m) for m in table["molecule_id"]]
        table["curation_label"][1] = -1
        f["molecules"]["table"][:] = table
    for result in results:
        with pytest.raises(PlotChangedError, match="draw the plot again"):
            molecules_in_region(project, result, everywhere, model_name=MODEL)
    # The same counts from other data are another plot too.
    with record_reads() as cohort:
        now = population_apparent_e_histogram(project)
    assert cohort.molecule_ids == {ids[0], ids[2]}
    same = cohort.fingerprint
    assert molecules_in_region(project, now, everywhere, fingerprint=same).molecules
    with pytest.raises(PlotChangedError):
        molecules_in_region(project, now, everywhere, fingerprint="other")


def test_a_density_that_stays_the_same_over_fewer_values_is_refused(tmp_path) -> None:
    """Two molecules with the same trace have the density of one of them."""
    from _analysis_store import build_store_with_model

    states = np.array([[0, 1] * 20] * 2)
    project, keys = build_store_with_model(tmp_path, states, np.array([0.2, 0.8]), model_name=MODEL)
    everywhere = PlotRegion((-9, 99), (-9, 99))

    def draw():
        return [
            population_apparent_e_histogram(project, density=True),
            population_time_signal_histogram2d(project, density=True),
            population_transition_density(project, MODEL, density=True),
        ]

    before = draw()
    for result in before:
        found = molecules_in_region(project, result, everywhere, model_name=MODEL)
        assert len(found.molecules) == 2
    project.reject(keys[1])
    for old, now in zip(before, draw(), strict=True):
        np.testing.assert_allclose(old.counts, now.counts)
        with pytest.raises(PlotChangedError):
            molecules_in_region(project, old, everywhere, model_name=MODEL)


def test_a_region_or_a_result_that_cannot_be_read_is_refused(noisy, fitted) -> None:
    path, _ = noisy
    with pytest.raises(ValueError, match="two finite numbers"):
        PlotRegion((0.1, float("nan")))
    assert PlotRegion((0.4, 0.1), (3, 2)) == PlotRegion((0.1, 0.4), (2, 3))
    heatmap = population_time_signal_histogram2d(path)
    with pytest.raises(ValueError, match="y axis"):
        molecules_in_region(path, heatmap, PlotRegion((0, 5)))
    weighted = population_apparent_e_histogram(path, per_molecule_equal_weight=True)
    with pytest.raises(ValueError, match="weights each molecule"):
        molecules_in_region(path, weighted, PlotRegion((0, 1)))
    tdp = population_transition_density(fitted[0], MODEL)
    with pytest.raises(ValueError, match="model_name"):
        molecules_in_region(fitted[0], tdp, PlotRegion((0, 1), (0, 1)))
    with pytest.raises(TypeError, match="has no regions"):
        molecules_in_region(path, object(), PlotRegion((0, 1)))


def test_the_mapping_imports_no_qt() -> None:
    code = (
        "import sys, tether.analysis.region, tether.services.plots; "
        "sys.exit(any(m.split('.')[0] in ('PySide6', 'pyqtgraph') for m in sys.modules))"
    )
    assert subprocess.run([sys.executable, "-c", code], timeout=120).returncode == 0
