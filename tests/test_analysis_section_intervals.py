# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""**Error bars over replicates** in the settings of the Analyze page (#2459, ADR-0180).

Headless ``pytest-qt`` tests, on a real store of six movies. They check that:

* the box shows only for a plot that has an interval, is off by default, and draws the intervals
  and the value of each replicate when it is on;
* with the box off again, the exported figure is the same, byte for byte;
* with too few replicates the plot is drawn, and the figure and the status line give the reason;
* a composition keeps the box, and a file of an older format version opens with it off;
* the provenance file and the data tables of the figure hold the intervals;
* in a dark theme the band and the replicate lines are as easy to see as on white, and a light
  theme and an exported file draw them as before (#2619).

``tests/test_analysis_set_intervals.py`` has the layer with biological replicates.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import pickle

import pytest

from tether.gui import theme
from tether.services.compositions import PlotComposition
from tether.services.exports import figure_files
from tether.services.plots import INTERVAL_PLOTS, PLOTS, PlotSeries

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

MODEL = "vbconhmm"
HISTOGRAM = "population_apparent_e_histogram"
OVERLAY = "population_model_gaussian_overlay"
TECHNICAL = "Pointwise 95% CI, 6 movies (technical variation only)"
TOO_FEW = "2 movies, and 3 are needed"
WHEN = "2026-01-01T00:00:00+00:00"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    from _analysis_store import build_replicate_store

    project, _movies = build_replicate_store(tmp_path_factory.mktemp("intervals"))
    return project.path


@pytest.fixture
def page(qtbot, store):
    """The page on ``store``, with the messages of its status line in ``page.said``."""
    from tether.gui.analysis_section import AnalysisSection

    said: list[str] = []
    section = AnalysisSection(status=said.append)
    section.said = said
    qtbot.addWidget(section.widget)
    section.set_project(store)
    yield section
    section.close()


def _box(page):
    return page.setting_fields["intervals"]


def _words(figure) -> str:
    from matplotlib.text import Text

    return "\n".join(t.get_text() for t in figure.findobj(Text))


def test_the_box_shows_only_for_a_plot_with_an_interval(page) -> None:
    shown = set()
    for spec in PLOTS:
        page.set_plot(spec.id)
        if "intervals" in page.shown_settings:
            shown.add(spec.id)
            assert not _box(page).isChecked()
    assert shown == INTERVAL_PLOTS


@pytest.mark.parametrize("plot_id", sorted(INTERVAL_PLOTS))
def test_the_box_draws_the_intervals_and_the_value_of_each_replicate(page, plot_id) -> None:
    page.set_plot(plot_id)
    assert page.outcome.drawn and page.outcome.intervals == ()
    before = len(page.figure.axes[0].findobj())
    _box(page).click()
    assert _box(page).isChecked() and page.settings == {"intervals": True}
    (given,) = page.outcome.intervals
    assert given and all(i.drawn and i.level == "technical" for i in given)
    assert TECHNICAL in _words(page.figure)
    assert len(page.figure.axes[0].findobj()) >= before + 6  # one mark for each movie
    assert "no error bars" not in page.said[-1]


def test_the_figure_is_the_same_after_a_reset(page, tmp_path) -> None:
    page.set_plot(HISTOGRAM)
    (tmp_path / "before").mkdir()
    (tmp_path / "after").mkdir()

    def files(folder: str) -> list[bytes]:
        stem = tmp_path / folder / "figure"
        assert page.export_figure(stem, created_utc=WHEN) is not None, page.notice_text
        return [path.read_bytes() for path in figure_files(stem)]

    before = files("before")
    _box(page).click()
    page.set_plot(OVERLAY)
    assert not _box(page).isChecked()  # each plot has its own
    page.set_plot(HISTOGRAM)
    assert _box(page).isChecked()
    page.reset_settings()
    assert not _box(page).isChecked() and page.settings == {}
    assert files("after") == before


@pytest.mark.parametrize("plot_id", [HISTOGRAM, OVERLAY])
def test_too_few_replicates_are_said_on_the_figure_and_in_the_status_line(
    page, store, plot_id
) -> None:
    from tether.analysis.saved_selection import SavedSelection
    from tether.imaging.extract import read_molecules

    keys = [k.decode() for k in read_molecules(store)["molecule_key"]]
    page.add_series(PlotSeries("two movies", SavedSelection("two movies", store, keys[:12])))
    page.set_plot(plot_id)
    assert "error bars" not in page.said[-1]
    _box(page).click()
    assert page.outcome.drawn
    assert f"two movies: No error bars: {TOO_FEW}" in _words(page.figure)
    whole, two = page.said[-1].split("; ", 1)
    assert "no error bars" not in whole
    # One time, although the histogram with the model has three intervals.
    assert two == f"two movies: 12 molecule(s), no error bars: {TOO_FEW}"


def test_a_composition_keeps_the_box(page, store, tmp_path) -> None:
    page.set_plot(HISTOGRAM)
    _box(page).click()
    out = tmp_path / "bars.json"
    assert page.save_composition(out) is not None, page.notice_text
    data = json.loads(out.read_text(encoding="utf-8"))
    assert (data["version"], data["parameters"]["settings"]) == (9, {"intervals": True})
    _box(page).click()
    assert page.settings == {} and page.outcome.intervals == ()
    assert page.open_composition(out) is not None, page.notice_text
    assert _box(page).isChecked() and TECHNICAL in _words(page.figure)

    # A file of an older format version opens with the box off.
    older = PlotComposition(HISTOGRAM, str(store), (PlotSeries("all"),))
    assert older.to_dict()["version"] == 1
    out.write_text(older.to_text(), encoding="utf-8")
    assert page.open_composition(out) is not None, page.notice_text
    assert not _box(page).isChecked() and page.outcome.intervals == ()


def test_the_exported_figure_holds_the_intervals_and_the_replicate_values(page, tmp_path) -> None:
    from tether.analysis import export_figure

    page.set_plot("population_dwell_times")
    _box(page).click()
    (given,) = page.outcome.intervals
    records = [i.record() for i in given]
    result = page.export_figure(tmp_path / "window", created_utc=WHEN)
    assert result is not None, page.notice_text
    parameters = json.loads(result.provenance_path.read_bytes())["parameters"]
    assert parameters["series"][0]["intervals"] == records
    assert parameters["display"]["settings"]["intervals"] is True

    # The export of the window writes no data table (#1313), so write those of its figure here.
    tables = export_figure(
        pickle.loads(page._figure_copy),
        tmp_path / "tables",
        tether_export="plot:population_dwell_times",
        source="exp.tether",
        parameters={},
        formats=("svg",),
        data_csv=True,
    ).data_paths

    def rows(name: str) -> list[dict[str, str]]:
        lines = tables[name].read_text(encoding="utf-8").splitlines()
        table = csv.DictReader(line for line in lines if not line.startswith("#"))
        return [row for row in table if row["statistic"] == "survival"]

    assert [float(row["ci_low"]) for row in rows("intervals")] == given[0].low.tolist()
    assert {row["replicate"] for row in rows("replicates")} == {f"m{i}" for i in range(6)}


# --- the marks of an interval in a dark theme (#2619) ------------------------------

#: The least contrast to the plot area that the issue asks for.
LEAST = {"band": 1.44, "replicate": 2.15}
DARK_THEMES = [name for name in theme.THEME_NAMES if theme.theme(name).base == "dark"]


def _marks(figure) -> dict[str, list[tuple[float, ...]]]:
    """The color and the opacity of each band, each replicate line and each curve of ``figure``."""
    from matplotlib.colors import to_rgba
    from matplotlib.container import BarContainer
    from matplotlib.lines import Line2D

    from tether.analysis.interval_plot import _MARK_ATTR

    ax = figure.axes[0]
    assert not any(isinstance(c, BarContainer) for c in ax.containers)
    found: dict[str, list[tuple[float, ...]]] = {"band": [], "replicate": [], "curve": []}
    for artist in (*ax.collections, *ax.patches, *ax.lines):
        kind = getattr(artist, _MARK_ATTR, "curve")
        if isinstance(artist, Line2D):
            color = to_rgba(artist.get_color(), artist.get_alpha())
        elif kind == "band":
            (color,) = artist.get_facecolor()
        else:  # a histogram of one series is filled, and one of several is an outline
            color = artist.get_facecolor() if artist.get_fill() else artist.get_edgecolor()
        found[kind].append(tuple(float(v) for v in color))
    return found


def _contrast(color: tuple[float, ...], area: str) -> float:
    """The contrast of ``color``, drawn over ``area``, to ``area``."""
    *rgb, alpha = color
    ground = [v / 255 for v in theme.rgba(area)[:3]]
    drawn = [round(255 * (alpha * c + (1 - alpha) * g)) for c, g in zip(rgb, ground, strict=True)]
    return theme.contrast_ratio("#{:02x}{:02x}{:02x}".format(*drawn), area)


@pytest.mark.parametrize("n_series", [1, 4])
@pytest.mark.parametrize(
    "plot_id", [HISTOGRAM, "population_dwell_times", "population_transition_prob_histogram"]
)
def test_the_intervals_are_as_easy_to_see_in_a_dark_theme_as_on_white(
    store, plot_id, n_series
) -> None:
    """One series has the color of its plot, and four have every color of the cycle."""
    from tether.services.plots import ALL_MOLECULES, compose_plot

    series = [PlotSeries(f"{ALL_MOLECULES} {k}", None) for k in range(n_series)]
    outcome = compose_plot(store, plot_id, series, model_name=MODEL, intervals=True)
    assert outcome.drawn, outcome.missing
    own = _marks(outcome.figure)
    assert (len(own["band"]), len(own["replicate"])) == (n_series, 6 * n_series)
    assert len({color[:3] for color in own["band"]}) == n_series

    for name in theme.THEME_NAMES:
        active = theme.theme(name)
        with theme.figure_colors(outcome.figure, active):
            shown = _marks(outcome.figure)
        assert _marks(outcome.figure) == own, name
        if active.base == "light":
            assert (shown["band"], shown["replicate"]) == (own["band"], own["replicate"])
            continue
        area = active.color("plot-background")
        for kind, least in LEAST.items():
            for before, now in zip(own[kind], shown[kind], strict=True):
                assert now[:3] == before[:3]  # the color of the series stays
                assert _contrast(now, area) >= least, (name, kind, now)
                assert _contrast(now, area) >= _contrast(before, "#ffffff"), (name, kind, now)
        for k, band in enumerate(shown["band"]):
            (line,) = {c for c in shown["replicate"] if c[:3] == band[:3]}
            curve = [c for c in shown["curve"] if c[:3] == band[:3]]
            seen = [_contrast(c, area) for c in (band, line, *curve)]
            assert curve and seen[0] < seen[1] < min(seen[2:]), (name, k, seen)


@pytest.mark.parametrize("plot_id", [HISTOGRAM, "population_transition_prob_histogram"])
def test_the_lines_stay_weaker_than_a_filled_histogram_of_any_default_color(store, plot_id) -> None:
    """One series is a fill at an opacity of 0.7, and a user can give it each color of the cycle."""
    from tether.analysis.plot_export import SERIES_COLORS
    from tether.services.plots import ALL_MOLECULES, compose_plot

    for color in SERIES_COLORS:
        series = [PlotSeries(ALL_MOLECULES, None, color=color)]
        figure = compose_plot(store, plot_id, series, model_name=MODEL, intervals=True).figure
        for name in DARK_THEMES:
            with theme.figure_colors(figure, theme.theme(name)):
                shown = _marks(figure)
            area = theme.theme(name).color("plot-background")
            (band,), lines = shown["band"], shown["replicate"]
            fill = next(c for c in shown["curve"] if c[:3] == band[:3])
            weak, middle, strong = (_contrast(c, area) for c in (band, lines[0], fill))
            assert weak >= LEAST["band"] and middle >= LEAST["replicate"], (name, color)
            assert weak < middle < strong, (name, color, weak, middle, strong)


@pytest.mark.parametrize("color", ["#123456", "#000000", "#ffffff"])
def test_a_layer_color_that_dark_paper_hides_keeps_its_order(store, color) -> None:
    """No opacity reaches the floor for it, and the band still stays weaker than the lines."""
    from tether.services.plots import ALL_MOLECULES, compose_plot

    series = [PlotSeries(ALL_MOLECULES, None, color=color), PlotSeries("other", None)]
    figure = compose_plot(store, HISTOGRAM, series, intervals=True).figure
    own = _marks(figure)
    with theme.figure_colors(figure, theme.theme("dark")):
        shown = _marks(figure)
    assert _marks(figure) == own
    assert own["band"][0][3] <= shown["band"][0][3] < shown["replicate"][0][3] < 1


def test_the_intervals_follow_a_change_of_the_theme_and_an_export_does_not(
    page, qtbot, tmp_path
) -> None:
    def exported(folder: str) -> list[bytes]:
        (tmp_path / folder).mkdir()
        stem = tmp_path / folder / "figure"
        assert page.export_figure(stem, created_utc=WHEN) is not None, page.notice_text
        return [path.read_bytes() for path in figure_files(stem)]

    before = theme.mode()
    theme.set_mode("light")
    try:
        page.set_plot(HISTOGRAM)
        _box(page).click()
        figure, drawn = page.figure, []
        # The event comes inside the draw, while the figure has the colors of the theme.
        page.canvas.mpl_connect("draw_event", lambda _event: drawn.append(_marks(figure)))
        page.widget.resize(900, 700)
        page.widget.show()
        qtbot.waitUntil(lambda: bool(drawn), timeout=5000)
        light, own = drawn[-1], exported("light")
        for name in (*DARK_THEMES, "light"):
            drawn.clear()
            theme.set_mode(name)
            qtbot.waitUntil(lambda: bool(drawn), timeout=5000)
            for kind in LEAST:
                changed = drawn[-1][kind] != light[kind]
                assert changed == (name != "light"), (name, kind)
            assert page.figure is figure
            if name == "dark":
                assert exported("dark") == own
    finally:
        theme.set_mode(before)
