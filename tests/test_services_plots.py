# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The plot registry of the Analyze section (#374): every population plot, one renderer.

``tether.services.plots`` is Qt-free, so these run with no ``QApplication``. They check the
promises the section rests on:

* all sixteen population plot functions of ``tether.analysis`` have an entry — closing the
  "5 of 7 Appendix C plot types unreachable" defect — and nothing else does
  (``pooled_exit_rates`` pools rates and is not a plot);
* each entry draws one series and two named series on a store that has a model;
* the figure drawn is the ``Figure`` an export writes, through ``export_figure``;
* a plot whose prerequisites are missing says what is missing and draws nothing.
"""

from __future__ import annotations

import numpy as np
import pytest

from tether.services import plots
from tether.services.plots import (
    ALL_MOLECULES,
    PLOTS,
    STORED_FIT,
    PlotSeries,
    compose_plot,
    plot_region,
    plot_spec,
    region_molecules,
)

pytest.importorskip("matplotlib")

#: The fifteen entry points #374 names and the successive-frame cloud of #1085, in no
#: particular order.
SIXTEEN = {
    "population_anticorrelation_events",
    "population_raw_fret_cloud",
    "population_fret_cloud_alpha_shape",
    "population_fret_cloud_state_number_elbow",
    "population_cross_correlation",
    "population_dwell_times",
    "population_apparent_e_histogram",
    "population_apparent_e_histogram_ci",
    "per_condition_apparent_e_histograms",
    "population_model_gaussian_overlay",
    "population_time_signal_histogram2d",
    "population_transition_sync_histogram2d",
    "population_state_number",
    "population_transition_density",
    "population_transition_prob_histogram",
    "population_successive_frame_cloud",
}

MODEL = "vbconhmm"


@pytest.fixture(scope="module")
def modelled(tmp_path_factory):
    """A six-molecule store with a two-state model, and its molecule keys."""
    from _analysis_store import build_store_with_model

    n, t = 6, 60
    states = np.array([[(j // (5 + i)) % 2 for j in range(t)] for i in range(n)])
    project, keys = build_store_with_model(
        tmp_path_factory.mktemp("plots"), states, np.array([0.2, 0.8]), model_name=MODEL
    )
    return project.path, keys


@pytest.fixture(scope="module")
def unmodelled(tmp_path_factory):
    """A three-molecule store with explicit channels and no model."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(3)
    donor = rng.uniform(100.0, 200.0, size=(3, 30))
    acceptor = rng.uniform(100.0, 200.0, size=(3, 30))
    project, _keys = build_store_with_channels(tmp_path_factory.mktemp("bare"), donor, acceptor)
    return project.path


def _two(path, keys):
    from tether.analysis.saved_selection import SavedSelection

    half = len(keys) // 2
    return [
        PlotSeries("first", SavedSelection("first", path, keys[:half])),
        PlotSeries("second", SavedSelection("second", path, keys[half:])),
    ]


def _texts(figure) -> list[str]:
    from matplotlib.text import Text

    return [t.get_text() for t in figure.findobj(Text)]


# --- the registry ---------------------------------------------------------------


def test_the_registry_has_exactly_the_sixteen_population_plots() -> None:
    ids = [spec.id for spec in PLOTS]
    assert len(ids) == len(set(ids)) == 16
    assert set(ids) == SIXTEEN
    assert "pooled_exit_rates" not in ids  # a rate-pooling helper, not a plot


def test_each_entry_names_a_population_function_of_tether_analysis() -> None:
    import tether.analysis as analysis

    for spec in PLOTS:
        assert callable(getattr(analysis, spec.id)), spec.id
        assert spec.title.strip(), spec.id


def test_the_model_derived_entries_are_the_ones_that_take_a_model_name() -> None:
    import inspect

    import tether.analysis as analysis

    for spec in PLOTS:
        params = inspect.signature(getattr(analysis, spec.id)).parameters
        assert spec.needs_model == ("model_name" in params), spec.id


def test_an_unknown_plot_is_refused() -> None:
    with pytest.raises(KeyError, match="no plot 'population_no_such_plot'"):
        plot_spec("population_no_such_plot")


# --- drawing --------------------------------------------------------------------


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_each_entry_draws_one_series_and_two_named_series(modelled, plot_id) -> None:
    path, keys = modelled
    one = compose_plot(path, plot_id, [PlotSeries(ALL_MOLECULES, None)], model_name=MODEL)
    assert one.drawn, one.missing
    assert [label for label, _ in one.results] == [ALL_MOLECULES]

    two = compose_plot(path, plot_id, _two(path, keys), model_name=MODEL)
    assert two.drawn, two.missing
    assert [label for label, _ in two.results] == ["first", "second"]
    texts = " ".join(_texts(two.figure))
    assert "first" in texts and "second" in texts  # each series is named on the figure


def test_a_series_draws_its_own_molecules(modelled) -> None:
    from tether.analysis import population_apparent_e_histogram

    path, keys = modelled
    first, second = _two(path, keys)
    outcome = compose_plot(path, "population_apparent_e_histogram", [first, second])
    drawn = dict(outcome.results)
    for series in (first, second):
        expected = population_apparent_e_histogram(path, molecule_keys=series.selection)
        np.testing.assert_allclose(drawn[series.label].counts, expected.counts)
        assert drawn[series.label].n_molecules == expected.n_molecules == len(keys) // 2


def test_the_drawn_figure_is_the_figure_an_export_writes(modelled, tmp_path) -> None:
    # One renderer (ADR-0124): the section previews outcome.figure, and export_figure writes
    # that same Figure object, so what is previewed is what is exported.
    from tether.analysis.plot_export import export_figure

    path, keys = modelled
    outcome = compose_plot(
        path, "population_transition_density", _two(path, keys), model_name=MODEL
    )
    assert outcome.drawn
    result = export_figure(
        outcome.figure,
        tmp_path / "tdp",
        tether_export="test",
        source=str(path),
        parameters={},
        created_utc="2026-11-24T00:00:00Z",
    )
    assert set(result.paths) == {"pdf", "svg", "png"}
    assert all(p.is_file() for p in result.paths.values())
    assert outcome.figure.axes  # the figure was not consumed or replaced by the export


def test_no_title_shows_a_code_of_the_requirements() -> None:
    """Neither a registry title nor a figure's own title ends in a code such as (B2) (#2142)."""
    import re
    from pathlib import Path

    from tether.analysis import plot_export

    code = re.compile(r"\([A-Z]\d[a-z]?\)")
    assert [spec.title for spec in PLOTS if code.search(spec.title)] == []
    assert {spec.code for spec in PLOTS} == {None, "A1", "A2", "A2b", "B1", "B2", "B3", "C1"}
    source = Path(plot_export.__file__).read_text(encoding="utf-8")
    assert code.findall(source) == []


# --- missing prerequisites --------------------------------------------------------


def test_no_project_and_no_series_say_what_is_missing(modelled) -> None:
    path, _keys = modelled
    assert compose_plot(None, "population_apparent_e_histogram", []).missing == (
        "Open a project to draw a plot."
    )
    empty = compose_plot(path, "population_apparent_e_histogram", [])
    assert not empty.drawn and empty.figure is None
    assert empty.missing == (
        "FRET-efficiency histogram: add a selection to the layer list to draw it."
    )


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS if spec.needs_model])
def test_a_model_plot_on_a_project_with_no_model_names_the_missing_model(
    unmodelled, plot_id
) -> None:
    outcome = compose_plot(unmodelled, plot_id, [PlotSeries(ALL_MOLECULES, None)])
    assert not outcome.drawn and outcome.figure is None
    assert "needs an idealization model, and this project has none" in outcome.missing
    assert plot_spec(plot_id).title in outcome.missing


def test_a_model_plot_names_a_model_the_project_does_not_have(modelled) -> None:
    path, _keys = modelled
    series = [PlotSeries(ALL_MOLECULES, None)]
    unchosen = compose_plot(path, "population_state_number", series)
    assert unchosen.missing.endswith(f"Choose one of: {MODEL}.")
    absent = compose_plot(path, "population_state_number", series, model_name="ebhmm")
    assert "'ebhmm', which this project does not have" in absent.missing


@pytest.mark.parametrize(
    ("plot_id", "states", "words"),
    [
        ("population_dwell_times", {"state": 2}, "the state 2"),
        ("population_transition_prob_histogram", {"init_state": 5}, "the from-state 5"),
        ("population_transition_prob_histogram", {"final_state": -1}, "the to-state -1"),
    ],
)
def test_a_state_the_model_does_not_have_is_named(modelled, plot_id, states, words) -> None:
    path, _keys = modelled
    outcome = compose_plot(
        path, plot_id, [PlotSeries(ALL_MOLECULES, None)], model_name=MODEL, states=states
    )
    assert not outcome.drawn
    assert "which has the states 0 to 1" in outcome.missing
    assert f"{words} is not one" in outcome.missing


def test_a_refusal_of_the_population_function_is_shown_not_drawn(unmodelled, monkeypatch) -> None:
    import tether.analysis as analysis

    def refuse(*_args, **_kwargs):
        raise ValueError("the traces are too short for this lag")

    monkeypatch.setattr(analysis, "population_cross_correlation", refuse)
    outcome = compose_plot(
        unmodelled, "population_cross_correlation", [PlotSeries(ALL_MOLECULES, None)]
    )
    assert not outcome.drawn
    assert outcome.missing == (
        "Donor–acceptor cross-correlation cannot be drawn for 'All molecules': "
        "the traces are too short for this lag"
    )


def test_a_series_needs_a_label() -> None:
    with pytest.raises(ValueError, match="non-empty label"):
        PlotSeries("  ")


def test_the_presets_are_the_one_click_selections_of_the_project(modelled) -> None:
    path, keys = modelled
    presets = plots.selection_presets(path)
    assert list(presets) == list(plots.PRESET_TITLES)
    for groups in presets.values():
        assert sum(s.n_molecules for s in groups) == len(keys)
    assert plots.idealization_models(path) == [MODEL]


def test_the_states_of_a_model_are_listed_and_counted_without_its_paths(tmp_path) -> None:
    # #2064: a store whose paths cannot be read still lists and counts the states.
    import h5py

    from _analysis_store import build_store_with_model

    project, _keys = build_store_with_model(
        tmp_path, np.zeros((2, 20), dtype=int), np.array([0.2, 0.8]), model_name=MODEL
    )
    with h5py.File(project.path, "r+") as f:
        group = f["idealization"][MODEL]
        del group["state_path"], group["idealized"]

    assert plots.state_levels(project.path, MODEL) == pytest.approx([0.2, 0.8])
    assert plots._model_state_count(project.path, MODEL) == 2

    # A model that stores no means keeps its count, and has no level for a state.
    with h5py.File(project.path, "r+") as f:
        del f["idealization"][MODEL]["mean"]
    assert plots.state_levels(project.path, MODEL) == [None, None]
    assert plots._model_state_count(project.path, MODEL) == 2


# --- apparent E (#933) ----------------------------------------------------------


def test_the_plots_of_e_are_every_plot_but_the_four_that_draw_no_e() -> None:
    no_e = {
        "population_cross_correlation",
        "population_anticorrelation_events",
        "population_transition_prob_histogram",
        "population_state_number",
    }
    assert SIXTEEN - no_e == plots.APPARENT_E_PLOTS


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_each_value_of_e_a_figure_names_is_called_apparent(modelled, plot_id) -> None:
    # #933: no population function applies α or γ, so every E a figure names is apparent E
    # and says so; exactly the plots of APPARENT_E_PLOTS name one.
    path, keys = modelled
    for series in ([PlotSeries(ALL_MOLECULES, None)], _two(path, keys)):
        outcome = compose_plot(path, plot_id, series, model_name=MODEL)
        assert outcome.drawn, outcome.missing
        named = [t for t in _texts(outcome.figure) if "$E$" in t or " E " in f" {t} "]
        assert bool(named) == (plot_id in plots.APPARENT_E_PLOTS), (plot_id, named)
        assert all("apparent" in t.lower() for t in named), (plot_id, named)


# --- the molecules under the model Gaussians (#2638) ----------------------------

OVERLAY = "population_model_gaussian_overlay"


@pytest.fixture(scope="module")
def part_fitted(tmp_path_factory):
    """Six molecules, and a fit that holds the first two: the path, the keys and the ids."""
    from _analysis_store import build_store_with_model, read_molecules, to_str

    states = np.array([[(j // (5 + i)) % 2 for j in range(60)] for i in range(6)])
    project, keys = build_store_with_model(
        tmp_path_factory.mktemp("part"), states, np.array([0.2, 0.8]), fitted=2, model_name=MODEL
    )
    return project.path, keys, [to_str(m) for m in read_molecules(project.path)["molecule_id"]]


def _legend(figure) -> list[str]:
    return [t.get_text() for t in figure.axes[0].get_legend().get_texts()]


@pytest.mark.parametrize("counted", [False, True])
def test_the_histogram_under_the_gaussians_says_which_molecules_it_counts(
    part_fitted, counted
) -> None:
    from tether.analysis import population_apparent_e_histogram

    path, keys, ids = part_fitted
    settings = {"only_fitted": False} if counted else {}
    series = [PlotSeries(ALL_MOLECULES)]
    outcome = compose_plot(
        path, OVERLAY, series, model_name=MODEL, settings=settings, intervals=True
    )
    assert outcome.drawn, outcome.missing
    histogram, curves = outcome.results[0][1]
    read = slice(None) if counted else slice(2)
    alone = population_apparent_e_histogram(path, molecule_keys=keys[read])
    np.testing.assert_array_equal(histogram.counts, alone.counts)
    assert histogram.n_molecules == len(keys[read])
    # The list of the molecules behind a part of the plot has the same ones.
    found = region_molecules(path, outcome, 0, plot_region((-1e3, 1e3)))
    assert {m.molecule_id for m in found.molecules} | {i for i, _ in found.others} == set(ids[read])
    assert set(outcome.molecules[0].molecule_ids) == set(ids[read])

    does = "counts them, but the curves do not describe them" if counted else "leaves them out"
    assert outcome.warnings == (
        f"Layer 'All molecules': 4 of its 6 molecule(s) have no fit in the model 'vbconhmm'. "
        f"The histogram {does}.",
    )
    does = "counts them" if counted else "leaves them out"
    said = f"With no fit in the model: 4 of 6 molecules. The histogram {does}."
    assert said in outcome.footer
    (record,) = outcome.export_parameters()["series"]
    assert (record["without_fit_excluded"], record["without_fit_included"]) == (
        (0, 4) if counted else (4, 0)
    )
    # The curves are those of the fit in both.
    other = compose_plot(path, OVERLAY, [PlotSeries("a")], model_name=MODEL).results[0][1][1]
    np.testing.assert_array_equal(curves.total, other.total)


@pytest.mark.parametrize("include_stale", [False, True])
def test_a_molecule_with_no_fit_and_the_key_of_a_stale_fit_is_not_said_to_be_counted(
    tmp_path, include_stale
) -> None:
    import h5py

    from _analysis_store import build_store_with_model

    states = np.array([[(j // (5 + i)) % 2 for j in range(60)] for i in range(6)])
    stale = [False, True, False, False, False, False]
    project, _keys = build_store_with_model(
        tmp_path, states, np.array([0.2, 0.8]), fitted=2, stale=stale, model_name=MODEL
    )
    with h5py.File(project.path, "r+") as f:  # the last molecule takes the key of the second
        table = f["molecules/table"][:]
        table["molecule_key"][5] = table["molecule_key"][1]
        f["molecules/table"][:] = table
    series = [PlotSeries("a", include_stale=include_stale)]
    outcome = compose_plot(
        project.path, OVERLAY, series, model_name=MODEL, settings={"only_fitted": False}
    )
    assert outcome.drawn, outcome.missing
    (record,) = outcome.export_parameters()["series"]
    said = "counts them" if include_stale else "counts 3 of them"
    # Less the stale molecule, and the one with its key.
    assert outcome.results[0][1][0].n_molecules == (6 if include_stale else 4)
    assert record["without_fit_included"] == (4 if include_stale else 3)
    assert record["without_fit_excluded"] == (0 if include_stale else 1)
    assert f"The histogram {said}, but the curves do not" in outcome.warnings[0]
    assert f"The histogram {said}." in outcome.footer


@pytest.mark.parametrize("unusable", [1, 4])
def test_a_molecule_with_no_fit_and_no_finite_e_is_not_said_to_be_counted(
    tmp_path, unusable
) -> None:
    import h5py

    from _analysis_store import build_store_with_model

    states = np.array([[(j // (5 + i)) % 2 for j in range(60)] for i in range(6)])
    project, _keys = build_store_with_model(
        tmp_path, states, np.array([0.2, 0.8]), fitted=2, model_name=MODEL
    )
    with h5py.File(project.path, "r+") as f:  # the last molecules have no signal at all
        for layer in ("donor_corrected", "acceptor_corrected"):
            f["traces"][layer][6 - unusable :] = 0.0
    outcome = compose_plot(
        project.path,
        OVERLAY,
        [PlotSeries("a")],
        model_name=MODEL,
        settings={"only_fitted": False},
    )
    assert outcome.drawn, outcome.missing
    (record,) = outcome.export_parameters()["series"]
    histogram = outcome.results[0][1][0]
    assert histogram.n_molecules == 6 - unusable
    assert record["without_fit_included"] == histogram.n_molecules - 2
    assert record["without_fit_excluded"] == unusable
    said = "counts 3 of them" if unusable == 1 else "leaves them out"
    assert (
        f"4 of its 6 molecule(s) have no fit in the model {MODEL!r}. The histogram {said}"
        in (outcome.warnings[0])
    )
    assert f"The histogram {said}." in outcome.footer


def test_the_curve_is_named_a_stored_fit_when_each_molecule_of_the_layer_is_in_it(
    modelled,
) -> None:
    # One fit of two conditions, and a plot of one of them: nothing is left out, and the
    # curve is still not that of the layer.
    path, keys = modelled
    first, second = _two(path, keys)
    chosen = [PlotSeries(s.label, s.selection, color="#123456") for s in (first, second)]
    one = compose_plot(path, OVERLAY, [first], model_name=MODEL)
    two = compose_plot(path, OVERLAY, chosen, model_name=MODEL)
    assert STORED_FIT == "Stored fit; not refit to displayed layer."
    assert _legend(one.figure) == ["first", STORED_FIT]
    assert [t for t in _legend(two.figure) if STORED_FIT in t] == [
        f"first: {STORED_FIT}",
        f"second: {STORED_FIT}",
    ]
    assert {line.get_color() for line in two.figure.axes[0].lines} == {"#123456"}


def test_a_layer_whose_molecules_are_all_in_the_fit_is_drawn_as_before(modelled) -> None:
    from tether.analysis import population_apparent_e_histogram

    path, keys = modelled
    alone = population_apparent_e_histogram(path)
    for settings in ({}, {"only_fitted": False}):
        outcome = compose_plot(
            path, OVERLAY, [PlotSeries("All")], model_name=MODEL, settings=settings
        )
        np.testing.assert_array_equal(outcome.results[0][1][0].counts, alone.counts)
        assert outcome.warnings == () and "no fit" not in outcome.footer
        assert [e.n_without_fit for e in outcome.without_fit] == [0]


def test_only_the_histogram_under_the_gaussians_has_the_setting() -> None:
    assert [s.id for s in PLOTS if "only_fitted" in plots.setting_defaults(s.id)] == [OVERLAY]
    with pytest.raises(ValueError, match="'only_fitted' is true or false"):
        plots.check_settings(OVERLAY, {"only_fitted": 1})
