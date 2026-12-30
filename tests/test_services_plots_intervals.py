# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The error bars of a composed plot, over technical or biological replicates (#947, ADR-0180)."""

from __future__ import annotations

import csv
import json

import pytest

from tether.services.plots import (
    ALL_MOLECULES,
    INTERVAL_PLOTS,
    PLOTS,
    PlotSeries,
    check_settings,
    compose_plot,
    series_color,
    setting_defaults,
)

pytest.importorskip("matplotlib")

from tether.analysis.replicates import ReplicateAssignment  # noqa: E402

MODEL = "vbconhmm"
BAND = "population_apparent_e_histogram_ci"
HISTOGRAM = "population_apparent_e_histogram"
NESTED = "Pointwise 95% CI, 3 biological replicates (nested)"
TECHNICAL = "Pointwise 95% CI, 6 movies (technical variation only)"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    from _analysis_store import build_replicate_store

    project, movies = build_replicate_store(tmp_path_factory.mktemp("intervals"))
    days = ReplicateAssignment({m: f"day {i // 2}" for i, m in enumerate(movies)})
    return project.path, days


@pytest.fixture(scope="module")
def halves(store):
    """Two series: the first and the last three movies."""
    from tether.analysis.saved_selection import SavedSelection
    from tether.imaging.extract import read_molecules

    path, _days = store
    keys = [k.decode() for k in read_molecules(path)["molecule_key"]]
    return [
        PlotSeries("first", SavedSelection("first", path, keys[:18]), color="#123456"),
        PlotSeries("last", SavedSelection("last", path, keys[18:])),
    ]


def _all() -> list[PlotSeries]:
    return [PlotSeries(ALL_MOLECULES, None)]


def _words(figure) -> str:
    from matplotlib.text import Text

    return "\n".join(t.get_text() for t in figure.findobj(Text))


@pytest.mark.parametrize("plot_id", sorted(INTERVAL_PLOTS))
def test_each_plot_draws_its_intervals_and_names_the_level(store, halves, plot_id) -> None:
    path, days = store
    options = {"model_name": MODEL, "intervals": True}
    nested = compose_plot(path, plot_id, _all(), replicates=days, **options)
    assert nested.drawn, nested.missing
    assert NESTED in _words(nested.figure) and "technical" not in _words(nested.figure)
    assert all(i.level == "nested" and i.drawn for i in nested.intervals[0])

    technical = compose_plot(path, plot_id, halves, **options)
    assert technical.drawn, technical.missing
    for label in ("first", "last"):
        assert f"{label}: Pointwise 95% CI, 3 movies (technical variation only)" in _words(
            technical.figure
        )
    technical.figure.canvas.draw()


def test_the_figure_is_the_same_until_intervals_are_asked_for(store) -> None:
    path, days = store
    plain = compose_plot(path, HISTOGRAM, _all(), replicates=days)
    assert plain.intervals == () and "CI" not in _words(plain.figure)
    asked = compose_plot(path, HISTOGRAM, _all(), replicates=days, intervals=True)
    assert (asked.results[0][1].counts == plain.results[0][1].counts).all()
    added = len(asked.figure.axes[0].patches) - len(plain.figure.axes[0].patches)
    assert added == 3  # one curve for each replicate


def test_the_setting_asks_for_the_same_intervals_as_the_argument(store) -> None:
    """The setting is what a composition holds (#2459). It is off unless it is asked for."""
    path, days = store
    given = {"replicates": days}
    asked = compose_plot(path, HISTOGRAM, _all(), intervals=True, **given)
    chosen = compose_plot(path, HISTOGRAM, _all(), settings={"intervals": True}, **given)
    assert _words(chosen.figure) == _words(asked.figure) and NESTED in _words(asked.figure)
    assert chosen.settings == asked.settings and chosen.settings["intervals"] is True
    for settings in ({}, {"intervals": False}):
        plain = compose_plot(path, HISTOGRAM, _all(), settings=settings, **given)
        assert plain.intervals == () and plain.settings["intervals"] is False


def test_only_a_plot_with_an_interval_takes_the_setting() -> None:
    assert {s.id for s in PLOTS if "intervals" in setting_defaults(s.id)} == INTERVAL_PLOTS
    assert not any(setting_defaults(p)["intervals"] for p in INTERVAL_PLOTS)
    with pytest.raises(ValueError, match="takes no setting 'intervals'"):
        check_settings("population_transition_density", {"intervals": True})
    with pytest.raises(ValueError, match="'intervals' is true or false, not 1"):
        check_settings(HISTOGRAM, {"intervals": 1})


def test_the_molecule_band_is_not_drawn_on_biological_replicates(store) -> None:
    """Its molecules are not one independent sample, so the nested interval takes its place."""
    path, days = store
    band = compose_plot(path, BAND, _all())
    assert "Pointwise 95% CI of molecules (technical variation only)" in _words(band.figure)
    legend = band.figure.axes[0].get_legend()  # short: a long label would cover the low-E peak
    assert [t.get_text() for t in legend.get_texts()] == ["All molecules", "95% CI"]
    assert band.intervals == ()
    technical = ReplicateAssignment(technical={"m0": "sha"})
    assert compose_plot(path, BAND, _all(), replicates=technical).intervals == ()
    elsewhere = ReplicateAssignment({"another movie": "day 1"})
    assert compose_plot(path, BAND, _all(), replicates=elsewhere).intervals == ()

    nested = compose_plot(path, BAND, _all(), replicates=days)
    assert NESTED in _words(nested.figure)
    assert "of molecules" not in _words(nested.figure)
    assert not hasattr(nested.results[0][1], "ci_low")


def test_a_figure_with_too_few_replicates_says_why_it_has_no_interval(store) -> None:
    path, days = store
    two = ReplicateAssignment(
        {m: "day 1" if d == "day 1" else "x" for m, d in days.biological.items()}
    )
    outcome = compose_plot(path, BAND, _all(), replicates=two)
    assert "No error bars: 2 biological replicates, and 3 are needed" in _words(outcome.figure)
    assert not outcome.figure.axes[0].collections  # no band
    some = ReplicateAssignment(dict(list(days.biological.items())[:5]))
    outcome = compose_plot(path, HISTOGRAM, _all(), replicates=some, intervals=True)
    assert "No error bars: 1 movie with no biological replicate" in _words(outcome.figure)


def test_rates_and_states_are_written_with_their_intervals(store) -> None:
    path, days = store
    options = {"model_name": MODEL, "intervals": True, "replicates": days}
    dwell = compose_plot(path, "population_dwell_times", _all(), **options)
    assert "\nk = " in _words(dwell.figure) and "] per frame" in _words(dwell.figure)
    states = compose_plot(path, "population_model_gaussian_overlay", _all(), **options)
    words = _words(states.figure)
    assert "state 0: " in words and "of frames, apparent E 0.2 [0.2, 0.2]" in words


def test_the_intervals_take_the_color_of_their_series(store, halves) -> None:
    from matplotlib.colors import to_hex

    path, _days = store
    outcome = compose_plot(path, HISTOGRAM, halves, intervals=True)
    bands = [to_hex(c.get_facecolor()[0]) for c in outcome.figure.axes[0].collections]
    assert bands == ["#123456", series_color(HISTOGRAM, 1, 2)]


def test_the_lines_under_the_title_do_not_reach_it(store, halves) -> None:
    path, _days = store
    outcome = compose_plot(
        path, "population_model_gaussian_overlay", halves, model_name=MODEL, intervals=True
    )
    outcome.figure.canvas.draw()
    ax = outcome.figure.axes[0]
    (note,) = [t for t in ax.texts if "95% CI" in t.get_text()]
    assert note.get_text().count("\n") == 5
    assert note.get_window_extent().y1 <= ax.title.get_window_extent().y0


def test_a_survival_band_that_reaches_zero_keeps_the_axis(store) -> None:
    path, _days = store
    options = {"model_name": MODEL}
    plain = compose_plot(path, "population_dwell_times", _all(), **options)
    banded = compose_plot(path, "population_dwell_times", _all(), intervals=True, **options)
    assert (banded.intervals[0][0].low == 0).any()
    assert banded.figure.axes[0].get_ylim() == pytest.approx(plain.figure.axes[0].get_ylim())


def test_a_rate_at_a_verified_second_per_frame_is_per_second(store) -> None:
    """The rate with its interval has the unit of the rate beside the fit (#941)."""
    from tether.analysis.plot_data import data_tables
    from tether.analysis.plot_export import _PLOTTED_ATTR

    path, days = store
    outcome = compose_plot(
        path,
        "population_dwell_times",
        _all(),
        model_name=MODEL,
        intervals=True,
        frame_times=dict.fromkeys(days.biological, 1.0),
    )
    rates = [w for w in _words(outcome.figure).splitlines() if w.startswith("k = ")]
    assert len(rates) == 2 and all(rate.endswith(" s$^{-1}$") for rate in rates)
    tables = {t.name: t for t in data_tables(getattr(outcome.figure, _PLOTTED_ATTR))}
    of_time = {row[tables["intervals"].columns.index("x_is")] for row in tables["intervals"].rows}
    assert of_time == {"dwell time (s)", "rate"}


def test_a_plot_without_intervals_says_so(store) -> None:
    path, _days = store
    spec = next(spec for spec in PLOTS if spec.id not in INTERVAL_PLOTS)
    outcome = compose_plot(path, spec.id, _all(), model_name=MODEL, intervals=True)
    assert outcome.drawn and outcome.intervals == ()
    assert f"{spec.title} has no error bars." in outcome.warnings


def test_an_export_records_the_intervals_and_writes_their_numbers(store, halves, tmp_path) -> None:
    from tether.analysis import export_figure

    path, days = store
    outcome = compose_plot(
        path,
        "population_dwell_times",
        halves,
        model_name=MODEL,
        intervals=True,
        replicates=ReplicateAssignment({m: m for m in days.biological}),
    )
    written = export_figure(
        outcome.figure,
        tmp_path / "dwell",
        tether_export="population_dwell_times",
        source=path.name,
        parameters=outcome.export_parameters(),
        formats=("svg",),
        data_csv=True,
    )
    record = json.loads(written.provenance_path.read_text(encoding="utf-8"))["parameters"]
    first = record["series"][0]
    assert first["label"] == "first"
    assert [i["statistic"] for i in first["intervals"]] == ["survival", "rate"]
    stamp = first["intervals"][0]
    assert stamp["level"] == "nested" and stamp["replicates"] == ["m0", "m1", "m2"]
    assert (stamp["n_resamples"], stamp["ci_level"], stamp["seed"]) == (1000, 0.95, 0)
    assert "bootstrap" in stamp["method"]

    def read(name: str) -> list[dict[str, str]]:
        lines = written.data_paths[name].read_text(encoding="utf-8").splitlines()
        return list(csv.DictReader(line for line in lines if not line.startswith("#")))

    interval = outcome.intervals[1][0]
    rows = [r for r in read("intervals") if (r["series"], r["statistic"]) == ("last", "survival")]
    assert [float(r["ci_low"]) for r in rows] == interval.low.tolist()
    assert [float(r["value"]) for r in rows] == interval.estimate.tolist()
    assert {r["x_is"] for r in rows} == {"dwell time (frames)"}
    single = [
        float(r["value"])
        for r in read("replicates")
        if (r["series"], r["statistic"], r["replicate"]) == ("last", "survival", "m4")
    ]
    assert single == interval.replicate_values[1].tolist()


def test_a_rare_state_and_an_empty_bin_are_labelled_in_the_export(tmp_path) -> None:
    """An empty bin was not observed, which its interval of zero width does not say (ADR-0180)."""
    from _analysis_store import build_replicate_store
    from tether.analysis import export_figure

    project, movies = build_replicate_store(tmp_path, rare=True)
    outcome = compose_plot(
        project.path,
        "population_model_gaussian_overlay",
        _all(),
        model_name=MODEL,
        intervals=True,
        replicates=ReplicateAssignment({m: f"day {i // 2}" for i, m in enumerate(movies)}),
    )
    words = _words(outcome.figure)
    assert "Pointwise 95% CI" in words
    rare = outcome.intervals[0][1].estimate[2]
    assert 0.015 < rare < 0.025
    assert f"state 2: {100 * rare:.2g}% [0%, " in words and "state 3: not observed" in words

    written = export_figure(
        outcome.figure,
        tmp_path / "rare",
        tether_export="population_model_gaussian_overlay",
        source="exp.tether",
        parameters=outcome.export_parameters(),
        formats=("svg",),
        data_csv=True,
    )
    lines = written.data_paths["intervals"].read_text(encoding="utf-8").splitlines()
    rows = list(csv.DictReader(line for line in lines if not line.startswith("#")))
    shares = [r for r in rows if r["statistic"] == "state share"]
    assert [r["observed"] for r in shares] == ["1", "1", "1", "0"]
    assert float(shares[2]["ci_low"]) < 0.02 < float(shares[2]["ci_high"])
    bins = [r for r in rows if r["statistic"] == "histogram"]
    assert {r["observed"] for r in bins if float(r["value"]) == 0} == {"0"}
    assert {r["observed"] for r in bins if float(r["value"]) > 0} == {"1"}
    record = json.loads(written.provenance_path.read_text(encoding="utf-8"))["parameters"]
    histogram, share, _mean = record["series"][0]["intervals"]
    assert histogram["pointwise"] and histogram["is_share"]
    assert histogram["n_not_observed"] == sum(r["observed"] == "0" for r in bins)
    assert share["n_not_observed"] == 1


def test_a_very_rare_share_is_not_written_as_zero() -> None:
    from tether.analysis.interval_plot import _percent

    written = [_percent(share) for share in (0.0, 0.0034, 0.0186, 0.0994, 0.0996, 0.5, 1.0)]
    assert written == ["0%", "0.34%", "1.9%", "9.9%", "10%", "50%", "100%"]


def test_an_empty_bar_has_no_error_bar(store) -> None:
    path, days = store
    outcome = compose_plot(
        path, "population_state_number", _all(), model_name=MODEL, intervals=True, replicates=days
    )
    (counted,) = outcome.intervals[0]
    assert counted.not_observed.tolist() == [True, False]  # every molecule visits both states
    (bars,) = outcome.figure.axes[0].containers[-1:]
    assert [segment.size > 0 for segment in bars[2][0].get_segments()] == [False, True]


def test_the_tables_hold_the_intervals_as_they_were_drawn(store) -> None:
    from tether.analysis.plot_data import data_tables
    from tether.analysis.plot_export import _PLOTTED_ATTR

    outcome = compose_plot(store[0], HISTOGRAM, _all(), intervals=True)

    def lows() -> list[object]:
        tables = {t.name: t for t in data_tables(getattr(outcome.figure, _PLOTTED_ATTR))}
        table = tables["intervals"]
        return [row[table.columns.index("ci_low")] for row in table.rows]

    drawn = lows()
    outcome.intervals[0][0].low[:] = -1.0
    assert lows() == drawn


def test_replicate_intervals_do_not_join_a_band_of_molecules(store) -> None:
    """Else one figure would hold two intervals, one of them over molecules (ADR-0180)."""
    from tether.analysis import (
        population_apparent_e_histogram_ci,
        population_intervals,
        render_histogram1d,
    )
    from tether.analysis.interval_plot import draw_intervals

    banded = population_apparent_e_histogram_ci(store[0], n_resamples=20)
    intervals = [population_intervals(store[0], banded, assignment=store[1])]
    figure = render_histogram1d([("sample", banded)])
    with pytest.raises(ValueError, match=r"draw its `histogram`"):
        draw_intervals(figure, intervals)
    figure = render_histogram1d([("sample", banded.histogram)])
    draw_intervals(figure, intervals)
    assert NESTED in _words(figure)


def test_the_intervals_of_the_model_gaussians_can_come_alone(store) -> None:
    from tether.analysis import (
        population_apparent_e_histogram,
        population_dwell_times,
        population_intervals,
        population_model_gaussian_overlay,
        render_histogram1d,
    )
    from tether.analysis.interval_plot import draw_intervals

    path, days = store
    hist = population_apparent_e_histogram(path)
    overlay = population_model_gaussian_overlay(path, MODEL)
    of_states = population_intervals(path, overlay, model_name=MODEL, assignment=days)
    of_bins = population_intervals(path, hist, assignment=days)

    def drawn(intervals):
        figure = render_histogram1d([("sample", hist)], overlay=[overlay])
        before = len(figure.axes[0].findobj())
        draw_intervals(figure, [intervals])
        return _words(figure), len(figure.axes[0].findobj()) - before

    words, _ = drawn(of_states)
    assert NESTED in words and "state 1: " in words and "of frames, apparent E" in words
    # The order of the intervals does not matter.
    assert drawn((*of_states, *of_bins)) == drawn((*of_bins, *of_states))

    dwell = population_dwell_times(path, MODEL, state=0)[0]
    of_dwell = population_intervals(path, dwell, model_name=MODEL, assignment=days)
    with pytest.raises(ValueError, match="is a Histogram1D, with no 'survival'"):
        drawn(of_dwell)


def test_intervals_need_a_figure_of_series(store) -> None:
    from tether.analysis import population_apparent_e_histogram, render_histogram1d
    from tether.analysis.interval_plot import draw_intervals

    hist = population_apparent_e_histogram(store[0])
    with pytest.raises(ValueError, match="series"):
        draw_intervals(render_histogram1d(hist), [()])
    with pytest.raises(ValueError, match="0 entries of intervals for 1 series"):
        draw_intervals(render_histogram1d([("all", hist)]), [])
