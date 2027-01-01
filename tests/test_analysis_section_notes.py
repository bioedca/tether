# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The lines between the title and the axes of an Analyze figure (#2321).

They stay inside the figure at each width, from the first draw on, and ``N = …`` of a state-number
distribution lies there too, clear of each bar.
"""

from __future__ import annotations

import numpy as np
import pytest

from tether.analysis.plot_export import (
    _NOTE_LINE,
    _note_under_title,
    render_histogram1d,
    render_state_number,
    set_figure_footer,
)
from tether.analysis.state_number import state_number_counts
from tether.services.plots import footer_height

BAND = "population_apparent_e_histogram_ci"
SAID = "Pointwise 95% CI of molecules (technical variation only)"


def _note(figure, words):
    (note,) = [t for t in figure.axes[0].texts if words in t.get_text()]
    return note


def _assert_inside(figure, note) -> None:
    box, title = note.get_window_extent(), figure.axes[0].title.get_window_extent()
    assert box.x0 >= 0 and box.x1 <= figure.bbox.width
    assert box.y0 >= figure.axes[0].bbox.y1 and box.y1 <= title.y0
    assert title.y1 <= figure.bbox.height


@pytest.fixture
def project(tmp_path):
    from _analysis_store import build_store_with_model

    states = np.array([[(j // (4 + i)) % 2 for j in range(40)] for i in range(4)])
    built, _keys = build_store_with_model(tmp_path, states, np.array([0.25, 0.75]))
    return built.path


@pytest.mark.gui
def test_the_line_is_whole_at_the_first_draw_of_the_smallest_page(qtbot, project) -> None:
    from tether.gui import theme
    from tether.gui.analysis_section import AnalysisSection

    theme.install()  # the smallest width of the page depends on its fonts
    page = AnalysisSection()
    qtbot.addWidget(page.widget)
    try:
        page.set_project(project)
        page.set_plot(BAND)
        canvas, widths = page._canvas, []

        def look(_event) -> None:
            _assert_inside(canvas.figure, _note(canvas.figure, SAID))
            widths.append(canvas.width())

        canvas.mpl_connect("draw_event", look)
        page.widget.resize(page.widget.minimumSizeHint())
        with qtbot.waitExposed(page.widget):
            page.widget.show()
        canvas.draw()
        assert min(widths) < 330  # the line alone needs about 280 pixels
        assert _note(canvas.figure, SAID).get_text() == SAID
    finally:
        page.close()


@pytest.mark.gui
@pytest.mark.parametrize("width", [180, 240, 296, 330, 640])
def test_the_line_is_whole_on_a_canvas_of_each_width(qtbot, project, width) -> None:
    from tether.gui.analysis_section import _preview_canvas
    from tether.services.plots import PlotSeries, compose_plot

    figure = compose_plot(project, BAND, [PlotSeries("All molecules")]).figure
    boxes = []
    canvas = _preview_canvas()(figure, lambda _height: None)
    canvas.mpl_connect("draw_event", lambda _e: boxes.append(note.get_window_extent().extents))
    qtbot.addWidget(canvas)
    note = _note(figure, SAID)
    canvas.resize(width, 400)
    with qtbot.waitExposed(canvas):
        canvas.show()  # Qt gives the figure its size only now
    boxes.clear()
    canvas.draw()
    assert figure.bbox.width == pytest.approx(width * canvas.device_pixel_ratio, abs=1)
    _assert_inside(figure, note)
    assert note.get_text() == SAID
    canvas.draw()  # a second draw moves nothing
    assert boxes[1] == pytest.approx(boxes[0])


@pytest.mark.parametrize("size", [(6.4, 4.8), (2.96, 3.0), (2.96, 1.8)])
@pytest.mark.parametrize(
    ("more", "words"), [([], "N = 10"), ([np.arange(4)], "N = 11 (1 out of range)")]
)
def test_the_count_of_a_state_number_plot_lies_on_no_bar(size, more, words) -> None:
    paths = [np.array([0, 1, 1, 0])] * 9 + [np.zeros(4, dtype=int), *more]
    figure = render_state_number(state_number_counts(paths, states_high=2))
    axes = figure.axes[0]
    assert [bar.get_height() for bar in axes.patches][-1] == 9  # the last bar is the highest
    axes.set_ylim(0, 9)  # the user can set this range
    figure.set_size_inches(size)
    figure.draw_without_rendering()
    note = _note(figure, "N = ")
    assert note.get_text() == words
    assert not any(note.get_window_extent().overlaps(b.get_window_extent()) for b in axes.patches)
    _assert_inside(figure, note)


def test_long_lines_wrap_and_the_height_they_add_is_known() -> None:
    from tether.analysis.histogram import apparent_e_histogram

    figure = render_histogram1d(apparent_e_histogram(np.array([0.2, 0.3, 0.7, 0.8])))
    said = [f"Layer {k}: 95% CI of 5 biological replicates, resampled as wholes" for k in range(3)]
    _note_under_title(figure.axes[0], said[:1])
    _note_under_title(figure.axes[0], said[1:])
    note = _note(figure, "Layer 0")
    figure.axes[0].title.set_fontsize(9)
    figure.draw_without_rendering()
    assert footer_height(figure) == 0
    _assert_inside(figure, note)

    figure.set_size_inches(2.2, 3.0)
    figure.draw_without_rendering()
    _assert_inside(figure, note)
    added = footer_height(figure) / (_NOTE_LINE * figure.dpi / 72)
    assert added >= 3 and added == pytest.approx(round(added))
    set_figure_footer(figure, "A footer.")
    assert footer_height(figure) > added * _NOTE_LINE * figure.dpi / 72

    assert note.get_text().split("\n") == said  # the words stay
    assert figure.axes[0].title.get_fontsize() == 9  # as the caller set it


@pytest.fixture(scope="module")
def replicates(tmp_path_factory):
    """A store of six movies, three biological replicates, and two layers of three movies each."""
    from _analysis_store import build_replicate_store
    from tether.analysis.replicates import ReplicateAssignment
    from tether.analysis.saved_selection import SavedSelection
    from tether.imaging.extract import read_molecules
    from tether.services.plots import PlotSeries

    built, movies = build_replicate_store(tmp_path_factory.mktemp("notes"))
    path = built.path
    days = ReplicateAssignment({m: f"day {i // 2}" for i, m in enumerate(movies)})
    keys = [k.decode() for k in read_molecules(path)["molecule_key"]]
    halves = {"first": keys[:18], "last": keys[18:]}
    layers = [PlotSeries(name, SavedSelection(name, path, k)) for name, k in halves.items()]
    return path, days, [PlotSeries("All molecules")], layers


def _draw_as_the_page_does(figure, width: int) -> None:
    """Draw at ``width`` pixels, with the height that the page gives the preview."""
    figure.set_dpi(100)
    for _ in range(2):  # the page reads the height of the footer after a draw
        figure.set_size_inches(width / 100, (200 + footer_height(figure)) / 100)
    figure.draw_without_rendering()


@pytest.mark.parametrize("width", [296, 640])
def test_the_intervals_of_replicates_lie_under_the_count_and_inside(replicates, width) -> None:
    from tether.services.plots import compose_plot

    path, days, all_molecules, _layers = replicates
    options = {"model_name": "vbconhmm", "intervals": True, "replicates": days}
    figure = compose_plot(path, "population_state_number", all_molecules, **options).figure
    note = _note(figure, "N = 36")
    count, interval = note.get_text().split("\n")
    assert count == "N = 36" and "3 biological replicates (nested)" in interval
    _draw_as_the_page_does(figure, width)
    _assert_inside(figure, note)


def test_the_lines_of_two_layers_leave_the_plot_its_height(replicates) -> None:
    from tether.services.plots import compose_plot

    path, _days, _all, layers = replicates
    options = {"model_name": "vbconhmm", "intervals": True}
    figure = compose_plot(path, "population_model_gaussian_overlay", layers, **options).figure
    note = _note(figure, "first: ")
    assert note.get_text().count("\n") == 5  # for each layer, the interval and two states
    heights = []
    for width in (640, 296):
        _draw_as_the_page_does(figure, width)
        _assert_inside(figure, note)
        heights.append(figure.axes[0].bbox.height)
    assert note.added_lines() >= 2  # the narrow figure wraps them
    assert heights[1] == pytest.approx(heights[0], abs=6)
