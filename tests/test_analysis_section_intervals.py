# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""**Error bars over replicates** in the settings of the Analyze page (#2459, ADR-0180).

Headless ``pytest-qt`` tests, on a real store of six movies. They check that:

* the box shows only for a plot that has an interval, is off by default, and draws the intervals
  and the value of each replicate when it is on;
* with the box off again, the exported figure is the same, byte for byte;
* with too few replicates the plot is drawn, and the figure and the status line give the reason;
* a composition keeps the box, and a file of an older format version opens with it off;
* the provenance file and the data tables of the figure hold the intervals.

``tests/test_analysis_set_intervals.py`` has the layer with biological replicates.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import pickle

import pytest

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
