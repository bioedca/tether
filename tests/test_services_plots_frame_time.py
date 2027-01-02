# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The plot builder's frame-time policy (#376, ADR-0124): ``dt`` comes from the movies.

``tether.services.plots`` is Qt-free, so these run with no ``QApplication``. A two-movie store
(three molecules each) is drawn with each plot that has a time axis or a rate. They check:

* a series whose movies share one verified frame time is drawn in seconds with that ``dt``,
  and a fitted dwell rate comes out per second, not per frame;
* a series whose movies have different frame times — or one with and one without — is
  refused with the reason, and so are two series whose frame times differ;
* a series with no verified frame time is drawn in frames, the axis says so, and the outcome
  warns that its rates are per frame;
* the ``dt`` used and its source reach ``export_figure``'s provenance file;
* a plot with no time axis reads no frame time and is never refused for one;
* the transition-probability histogram is not one of ``TIME_PLOTS``, but each of its values is a
  probability per frame (#2669). It is refused for a mix of frame times as they are, and with no
  verified frame time it is drawn with a warning of its own. The figure, the footer, the data
  table and the provenance file give the frame time, and no number changes with it.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from tether.services.plots import (
    ALL_MOLECULES,
    PER_FRAME_PLOTS,
    PLOTS,
    RATE_PLOTS,
    TIME_PLOTS,
    PlotSeries,
    SeriesFrameTime,
    compose_plot,
)

pytest.importorskip("matplotlib")

MODEL = "vbconhmm"
DWELL = "population_dwell_times"
PROBABILITY = "population_transition_prob_histogram"


@pytest.fixture(scope="module")
def two_movies(tmp_path_factory):
    """A six-molecule store with a two-state model: rows 0-2 in ``mov-1``, 3-5 in ``mov-2``."""
    import h5py

    from _analysis_store import build_store_with_model

    n, t = 6, 60
    states = np.array([[(j // (5 + i)) % 2 for j in range(t)] for i in range(n)])
    project, keys = build_store_with_model(
        tmp_path_factory.mktemp("frame-time"), states, np.array([0.2, 0.8]), model_name=MODEL
    )
    with h5py.File(project.path, "r+") as handle:
        table = handle["molecules"]["table"][:]
        table["movie_id"][3:] = b"mov-2"
        handle["molecules"]["table"][:] = table
    return project.path, keys


def _series(path, label, keys):
    from tether.analysis.saved_selection import SavedSelection

    return PlotSeries(label, SavedSelection(label, path, keys))


def _xlabels(figure) -> list[str]:
    return [ax.get_xlabel() for ax in figure.axes if ax.get_xlabel()]


def test_the_time_plots_are_the_ones_whose_function_takes_a_frame_time() -> None:
    import inspect

    import tether.analysis as analysis

    for spec in PLOTS:
        params = inspect.signature(getattr(analysis, spec.id)).parameters
        if spec.id in TIME_PLOTS:
            assert spec.time_keyword in params, spec.id
        else:
            assert spec.time_keyword is None, spec.id
    # The elbow takes a time_dt but clusters E alone: no time axis, no rate.
    assert "population_fret_cloud_state_number_elbow" not in TIME_PLOTS
    assert {
        "population_dwell_times",
        "population_time_signal_histogram2d",
        "population_transition_sync_histogram2d",
        "population_raw_fret_cloud",
        "population_fret_cloud_alpha_shape",
    } == TIME_PLOTS


@pytest.mark.parametrize("plot_id", sorted(TIME_PLOTS))
def test_one_shared_verified_frame_time_draws_seconds(two_movies, plot_id) -> None:
    path, _keys = two_movies
    outcome = compose_plot(
        path,
        plot_id,
        [PlotSeries(ALL_MOLECULES, None)],
        model_name=MODEL,
        frame_times={"mov-1": 0.1, "mov-2": 0.1},
    )
    assert outcome.drawn, outcome.missing
    assert outcome.frame_times == (SeriesFrameTime(ALL_MOLECULES, 0.1, ("mov-1", "mov-2")),)
    assert any("(s)" in label for label in _xlabels(outcome.figure)), _xlabels(outcome.figure)
    assert outcome.warnings == ()


def test_the_dwell_rate_comes_out_per_second(two_movies) -> None:
    path, _keys = two_movies
    series = [PlotSeries(ALL_MOLECULES, None)]
    frames = compose_plot(path, DWELL, series, model_name=MODEL, frame_times={})
    seconds = compose_plot(
        path, DWELL, series, model_name=MODEL, frame_times={"mov-1": 0.1, "mov-2": 0.1}
    )
    per_frame = frames.results[0][1]
    per_second = seconds.results[0][1]
    assert per_frame.dt == 1.0
    assert per_second.dt == 0.1
    np.testing.assert_allclose(per_second.tau, per_frame.tau * 0.1)
    assert per_frame.fit is not None and per_second.fit is not None
    # tau scales by dt, so every fitted rate k (1 / time) scales by 1 / dt.
    k_frame = np.asarray(per_frame.fit.rates, dtype=float)
    k_second = np.asarray(per_second.fit.rates, dtype=float)
    np.testing.assert_allclose(k_second, k_frame / 0.1, rtol=1e-4)


@pytest.mark.parametrize("plot_id", sorted(TIME_PLOTS))
def test_movies_with_different_frame_times_are_refused(two_movies, plot_id) -> None:
    path, _keys = two_movies
    for frame_times in ({"mov-1": 0.1, "mov-2": 0.05}, {"mov-1": 0.1, "mov-2": None}):
        outcome = compose_plot(
            path,
            plot_id,
            [PlotSeries(ALL_MOLECULES, None)],
            model_name=MODEL,
            frame_times=frame_times,
        )
        assert not outcome.drawn
        assert outcome.figure is None
        assert "different frame times" in outcome.missing
        assert "mov-1: 0.1 s per frame" in outcome.missing
        assert "not averaged" in outcome.missing


def test_a_selection_from_one_movie_is_not_refused(two_movies) -> None:
    path, keys = two_movies
    outcome = compose_plot(
        path,
        DWELL,
        [_series(path, "first movie", keys[:3])],
        model_name=MODEL,
        frame_times={"mov-1": 0.1, "mov-2": 0.05},
    )
    assert outcome.drawn, outcome.missing
    assert outcome.frame_times[0].dt == 0.1
    assert outcome.frame_times[0].movie_ids == ("mov-1",)


def test_series_with_different_frame_times_are_refused(two_movies) -> None:
    path, keys = two_movies
    outcome = compose_plot(
        path,
        "population_time_signal_histogram2d",
        [_series(path, "fast", keys[:3]), _series(path, "slow", keys[3:])],
        frame_times={"mov-1": 0.1, "mov-2": 0.05},
    )
    assert not outcome.drawn
    assert "series have different frame times" in outcome.missing
    assert "'fast': 0.1 s per frame" in outcome.missing
    assert "one time axis" in outcome.missing


@pytest.mark.parametrize("plot_id", sorted(TIME_PLOTS))
def test_no_verified_frame_time_draws_frames_and_says_so(two_movies, plot_id) -> None:
    path, _keys = two_movies
    outcome = compose_plot(
        path,
        plot_id,
        [PlotSeries(ALL_MOLECULES, None)],
        model_name=MODEL,
        frame_times={"mov-1": None, "mov-2": None},
    )
    assert outcome.drawn, outcome.missing
    assert outcome.frame_times[0].dt is None
    labels = _xlabels(outcome.figure)
    assert labels and not any("(s)" in label for label in labels), labels
    assert any("frame" in label.lower() for label in labels), labels
    assert len(outcome.warnings) == 1
    assert "in frames" in outcome.warnings[0]
    assert "per frame, not per second" in outcome.warnings[0]


def test_two_series_with_no_frame_time_are_named_in_one_warning(two_movies) -> None:
    """The warning used to come once for each series, word for word but the name (#2142)."""
    path, keys = two_movies
    outcome = compose_plot(
        path,
        "population_time_signal_histogram2d",
        [_series(path, "first", keys[:2]), _series(path, "second", keys[2:])],
        frame_times={"mov-1": None, "mov-2": None},
    )
    assert outcome.drawn, outcome.missing
    (warning,) = outcome.warnings
    assert warning.startswith("'first' and 'second' have no verified frame time")


def test_no_frame_times_given_draws_frames_and_records_why(two_movies) -> None:
    path, _keys = two_movies
    outcome = compose_plot(path, DWELL, [PlotSeries(ALL_MOLECULES, None)], model_name=MODEL)
    assert outcome.drawn
    record = outcome.export_parameters()["series"][0]["frame_time"]
    assert record["dt"] is None
    assert record["time_unit"] == "frame"
    assert record["source"] == "no frame times were given; drawn in frames"


def test_the_dt_and_its_source_reach_the_export_provenance(two_movies, tmp_path) -> None:
    from tether.analysis.plot_export import export_figure

    path, keys = two_movies
    outcome = compose_plot(
        path,
        DWELL,
        [_series(path, "first", keys[:2]), _series(path, "second", keys[2:])],
        model_name=MODEL,
        frame_times={"mov-1": 0.1, "mov-2": 0.1},
    )
    assert outcome.drawn, outcome.missing
    result = export_figure(
        outcome.figure,
        tmp_path / "dwell",
        tether_export="test",
        source=str(path),
        parameters=outcome.export_parameters(),
        created_utc="2026-11-29T00:00:00Z",
    )
    stamped = json.loads(result.provenance_path.read_text())["parameters"]
    assert stamped["model_name"] == MODEL
    frame = [(s["label"], s["frame_time"]) for s in stamped["series"]]
    source = "verified frame time of the series' movies (#911 record)"
    assert frame == [
        ("first", {"dt": 0.1, "time_unit": "s", "source": source, "movie_ids": ["mov-1"]}),
        (
            "second",
            {"dt": 0.1, "time_unit": "s", "source": source, "movie_ids": ["mov-1", "mov-2"]},
        ),
    ]
    # The staleness record of #375 is still there beside it.
    assert all("include_stale" in s for s in stamped["series"])


def test_a_plot_with_no_time_axis_is_not_refused_for_mixed_frame_times(two_movies) -> None:
    path, _keys = two_movies
    outcome = compose_plot(
        path,
        "population_apparent_e_histogram",
        [PlotSeries(ALL_MOLECULES, None)],
        frame_times={"mov-1": 0.1, "mov-2": 0.05},
    )
    assert outcome.drawn, outcome.missing
    assert outcome.frame_times == ()
    assert "frame_time" not in outcome.export_parameters()["series"][0]


@pytest.mark.parametrize("plot_id", sorted(TIME_PLOTS))
def test_a_verified_one_second_frame_time_is_labelled_in_seconds(two_movies, plot_id) -> None:
    # The renderers tell seconds from frames by dt != 1.0 (Codex review of fb28842).
    path, _keys = two_movies
    outcome = compose_plot(
        path,
        plot_id,
        [PlotSeries(ALL_MOLECULES, None)],
        model_name=MODEL,
        frame_times={"mov-1": 1.0, "mov-2": 1.0},
    )
    assert outcome.drawn, outcome.missing
    assert outcome.frame_times[0].dt == 1.0
    labels = _xlabels(outcome.figure)
    assert any("(s)" in label for label in labels), labels
    assert not any("frame" in label.lower() for label in labels), labels


@pytest.fixture
def half_fitted(tmp_path):
    """The two-movie store whose model holds only the ``mov-1`` molecules (rows 0-2)."""
    import h5py

    from _analysis_store import build_store_with_model

    n, t = 6, 60
    states = np.array([[(j // (5 + i)) % 2 for j in range(t)] for i in range(n)])
    project, keys = build_store_with_model(tmp_path, states, np.array([0.2, 0.8]), model_name=MODEL)
    with h5py.File(project.path, "r+") as handle:
        table = handle["molecules"]["table"][:]
        table["movie_id"][3:] = b"mov-2"
        # Rows 3-5 get identities the model never saw: they are not in its fit.
        table["molecule_id"][3:] = [b"unfitted-3", b"unfitted-4", b"unfitted-5"]
        handle["molecules"]["table"][:] = table
    return project.path, keys


@pytest.mark.parametrize("include_stale", [False, True])
def test_a_model_plot_reads_only_the_movies_of_the_fitted_molecules(
    half_fitted, include_stale
) -> None:
    # An unfitted movie with another frame time contributes nothing, so it refuses nothing
    # (Codex review of fb28842).
    path, _keys = half_fitted
    outcome = compose_plot(
        path,
        DWELL,
        [PlotSeries(ALL_MOLECULES, None, include_stale)],
        model_name=MODEL,
        frame_times={"mov-1": 0.1, "mov-2": 0.05},
    )
    assert outcome.drawn, outcome.missing
    assert outcome.frame_times[0].movie_ids == ("mov-1",)
    assert outcome.frame_times[0].dt == 0.1


@pytest.mark.parametrize("plot_id", sorted(TIME_PLOTS))
def test_a_layer_that_reads_no_molecule_does_not_refuse_a_time_plot(half_fitted, plot_id) -> None:
    # A plot that is drawn in frames is drawn in seconds too (#2738).
    import h5py

    path, keys = half_fitted
    model = MODEL if next(spec for spec in PLOTS if spec.id == plot_id).needs_model else None
    if model is None:  # a plot that reads no model leaves out rejected molecules only
        with h5py.File(path, "r+") as handle:
            table = handle["molecules"]["table"][:]
            table["curation_label"][3:] = -1
            handle["molecules"]["table"][:] = table
    layers = [_series(path, "Mutant", keys[3:]), _series(path, "Wild type", keys[:3])]
    times = {"mov-1": 0.1, "mov-2": 0.05}
    frames = compose_plot(path, plot_id, layers, model_name=model)
    outcome = compose_plot(path, plot_id, layers, model_name=model, frame_times=times)
    if plot_id == "population_raw_fret_cloud":  # an empty layer has another grid of bins
        assert "must share their grid" in frames.missing
        assert "must share their grid" in outcome.missing
        return
    assert frames.drawn and outcome.drawn, outcome.missing
    assert any("(s)" in label for label in _xlabels(outcome.figure))
    empty, read = (entry.record() for entry in outcome.frame_times)
    assert (read["dt"], read["movie_ids"]) == (0.1, ["mov-1"])
    source = "the series reads no molecule; the verified frame time of the other series"
    assert empty == {"dt": 0.1, "time_unit": "s", "source": source, "movie_ids": []}


@pytest.mark.parametrize("other", [0.05, None])
def test_an_empty_layer_hides_no_mix_of_the_others(two_movies, other) -> None:
    path, keys = two_movies
    picked = {"Wild type": keys[:3], "No molecule": [], "Mutant": keys[3:]}
    layers = [_series(path, label, chosen) for label, chosen in picked.items()]
    times = {"mov-1": 0.1, "mov-2": other}
    outcome = compose_plot(path, "population_raw_fret_cloud", layers, frame_times=times)
    assert "'Wild type': 0.1 s per frame, 'Mutant'" in outcome.missing


# --- a probability per frame (#2669) ------------------------------------------------------------

SOURCE = "verified frame time of the series' movies (#911 record)"


def _probability(path, series=None, **given):
    series = [PlotSeries(ALL_MOLECULES, None)] if series is None else series
    return compose_plot(path, PROBABILITY, series, model_name=MODEL, **given)


def _notes(figure) -> str:
    return "\n".join(text.get_text() for text in figure.axes[0].texts)


def _values(outcome) -> list[list[float]]:
    return [result.probabilities.tolist() for _, result in outcome.results]


def test_one_trajectory_has_another_probability_at_another_frame_time() -> None:
    from tether.analysis import empirical_transition_probability

    every_50_ms = np.array([0, 0, 1, 1, 0])
    assert empirical_transition_probability(every_50_ms, 0, 1) == 0.5
    assert empirical_transition_probability(every_50_ms[::2], 0, 1) == 1.0


def test_the_probability_plot_needs_one_frame_time_and_is_no_time_plot() -> None:
    assert {PROBABILITY} == PER_FRAME_PLOTS
    assert not PER_FRAME_PLOTS & (TIME_PLOTS | RATE_PLOTS)
    reads = {spec.id for spec in PLOTS if spec.reads_frame_times}
    assert reads == TIME_PLOTS | PER_FRAME_PLOTS


@pytest.mark.parametrize("seconds", [0.1, 1.0])
def test_a_probability_names_its_frame_time_and_no_number_changes(two_movies, seconds) -> None:
    path, keys = two_movies
    series = [_series(path, "first", keys[:2]), _series(path, "second", keys[2:])]
    outcome = _probability(path, series, frame_times={"mov-1": seconds, "mov-2": seconds})
    assert outcome.drawn, outcome.missing
    assert outcome.warnings == ()
    (axes,) = outcome.figure.axes
    assert axes.get_xlabel() == "Transition probability per frame"
    assert axes.get_title() == "Transition probability per frame, $P(0\\to1)$"
    assert f"Frame time {seconds:g} s, verified" in _notes(outcome.figure)
    said = f"Transition probabilities are per frame, and the verified frame time is {seconds:g} s."
    assert said in outcome.footer
    assert outcome.rate_refusal is None
    # The numbers are those of the population function, which knows no frame time.
    assert _values(outcome) == _values(_probability(path, series))
    from tether.analysis import population_transition_prob_histogram

    for entry, (_, result) in zip(series, outcome.results, strict=True):
        plain = population_transition_prob_histogram(
            path, MODEL, 0, 1, molecule_keys=entry.selection
        )
        np.testing.assert_array_equal(result.probabilities, plain.probabilities)
        np.testing.assert_array_equal(result.counts, plain.counts)


@pytest.mark.parametrize("other", [0.05, None])
def test_probabilities_of_different_frame_times_are_refused(two_movies, other) -> None:
    path, keys = two_movies
    times = {"mov-1": 0.1, "mov-2": other}
    named = "no verified frame time" if other is None else "0.05 s per frame"
    layers = _probability(
        path,
        [_series(path, "fast", keys[:3]), _series(path, "slow", keys[3:])],
        frame_times=times,
    )
    assert layers.figure is None
    assert f"different frame times ('fast': 0.1 s per frame, 'slow': {named})" in layers.missing
    one = _probability(path, frame_times=times)
    assert one.figure is None
    assert f"different frame times (mov-1: 0.1 s per frame, mov-2: {named})" in one.missing
    for reason in (layers.missing, one.missing):
        assert "A transition probability is per frame" in reason
        assert "cannot be compared" in reason
        assert "time axis" not in reason and "rates" not in reason
    # One layer of one movie is drawn: the other movie is not in the plot.
    alone = _probability(path, [_series(path, "fast", keys[:3])], frame_times=times)
    assert alone.drawn, alone.missing


@pytest.mark.parametrize(
    ("given", "source"),
    [
        (
            {"frame_times": {"mov-1": None, "mov-2": None}},
            "the series' movies have no verified frame time; the length of a frame is not known",
        ),
        ({}, "no frame times were given; the length of a frame is not known"),
    ],
)
def test_a_probability_with_no_verified_frame_time_is_drawn_with_a_warning(
    two_movies, given, source
) -> None:
    path, keys = two_movies
    series = [_series(path, "first", keys[:2]), _series(path, "second", keys[2:])]
    outcome = _probability(path, series, **given)
    assert outcome.drawn, outcome.missing
    (warning,) = outcome.warnings
    assert warning.startswith("'first' and 'second' have no verified frame time")
    assert "per frame of an unknown length" in warning
    assert "in seconds" not in warning and "in frames" not in warning
    (one,) = _probability(path, **given).warnings
    assert one.startswith(f"{ALL_MOLECULES!r} has no verified frame time, so its ")
    assert "Frame time not verified" in _notes(outcome.figure)
    assert "are per frame, and the frame time is not verified." in outcome.footer
    for entry in outcome.export_parameters()["series"]:
        assert entry["frame_time"]["dt"] is None
        assert entry["frame_time"]["source"] == source


def test_the_frame_time_of_a_probability_reaches_every_file_of_the_export(
    two_movies, tmp_path
) -> None:
    from tether.analysis.plot_export import export_figure

    path, keys = two_movies
    outcome = _probability(
        path,
        [_series(path, "first", keys[:3]), _series(path, "second", keys[3:])],
        frame_times={"mov-1": 0.1, "mov-2": 0.1},
    )
    files = export_figure(
        outcome.figure,
        tmp_path / "probability",
        tether_export="test",
        source=str(path),
        parameters=outcome.export_parameters(),
        formats=("svg",),
        created_utc="2027-01-01T00:00:00Z",
        data_csv=True,
    )
    stamped = json.loads(files.provenance_path.read_text(encoding="utf-8"))["parameters"]
    assert [entry["frame_time"] for entry in stamped["series"]] == [
        {"dt": 0.1, "probability_unit": "per frame", "source": SOURCE, "movie_ids": [movie]}
        for movie in ("mov-1", "mov-2")
    ]
    said = "Transition probabilities are per frame, and the verified frame time is 0.1 s."
    assert said in stamped["footer"]["default"]
    for table in files.data_paths.values():
        header = [n for n in table.read_text(encoding="utf-8").splitlines() if n.startswith("#")]
        assert any(n.startswith("# footer: ") and said in n for n in header)
        (units,) = (n for n in header if n.startswith("# units: "))
        assert "transition probability per frame" in units


def test_layers_with_a_model_of_their_own_follow_the_rule_too(two_movies) -> None:
    from dataclasses import replace

    from tether.services.plots import LayerModel

    path, keys = two_movies
    own = LayerModel(MODEL, (("init_state", 0), ("final_state", 1)))
    series = [
        replace(_series(path, "first", keys[:3]), model=own),
        replace(_series(path, "second", keys[3:]), model=own),
    ]
    mixed = compose_plot(path, PROBABILITY, series, frame_times={"mov-1": 0.1, "mov-2": 0.05})
    assert mixed.figure is None and "different frame times" in mixed.missing
    drawn = compose_plot(path, PROBABILITY, series, frame_times={"mov-1": 0.1, "mov-2": 0.1})
    assert drawn.drawn, drawn.missing
    assert "2 states" in _notes(drawn.figure) and "Frame time 0.1 s" in _notes(drawn.figure)


def test_a_layer_that_reads_no_molecule_does_not_refuse_the_probability_plot(half_fitted) -> None:
    # The gate review of da1d0e69: the plot of the other layer is valid, as before the rule.
    path, keys = half_fitted
    fitted, empty = _series(path, "Wild type", keys[:3]), _series(path, "Mutant", keys[3:])
    for layers in ([fitted, empty], [empty, fitted]):
        outcome = _probability(path, layers, frame_times={"mov-1": 0.1, "mov-2": 0.05})
        assert outcome.drawn, outcome.missing
        assert "Frame time 0.1 s, verified" in _notes(outcome.figure)
        assert not any("frame time" in warning for warning in outcome.warnings)
        records = {entry.label: entry.record() for entry in outcome.frame_times}
        assert records["Mutant"] == {
            "dt": 0.1,
            "probability_unit": "per frame",
            "source": "the series reads no molecule; the verified frame time of the other series",
            "movie_ids": [],
        }
        assert records["Wild type"]["source"] == SOURCE
