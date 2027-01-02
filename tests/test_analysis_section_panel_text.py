# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The text inside a transition-density panel is whole or absent (#2586)."""

from __future__ import annotations

from dataclasses import replace
from functools import wraps

import numpy as np
import pytest

TDP = "population_transition_density"
SMOOTHED = "Smoothed for display (σ = 2 bins)"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    from _analysis_store import build_store_with_model

    states = np.array([[(j // (4 + i)) % 2 for j in range(40)] for i in range(6)])
    built, keys = build_store_with_model(
        tmp_path_factory.mktemp("panel_text"), states, np.array([0.25, 0.75])
    )
    return built.path, keys


def _layers(store, count):
    from tether.analysis.saved_selection import SavedSelection
    from tether.services.plots import PlotSeries

    path, keys = store
    if count == 1:
        return [PlotSeries("All molecules")]
    return [PlotSeries(f"L{k}", SavedSelection(f"L{k}", path, keys)) for k in range(count)]


@pytest.fixture
def larger_numbers(monkeypatch):
    from tether import analysis

    count = analysis.population_transition_density

    @wraps(count)
    def counted(*args, **kwargs):
        return replace(count(*args, **kwargs), n_transitions=1234, n_molecules=567)

    monkeypatch.setattr(analysis, "population_transition_density", counted)


@pytest.fixture
def writing(monkeypatch):
    """Draw a figure, and return the lines that were drawn inside each panel.

    Each text that was drawn must be whole, lie in its panel and be clear of the other one.
    """
    from matplotlib.backend_bases import RendererBase
    from matplotlib.backends.backend_agg import RendererAgg
    from matplotlib.text import Text

    from tether.services.plots import matplotlib_defaults

    lines: list[str] = []
    drawn: dict[Text, tuple] = {}
    draw = Text.draw

    def recorded(draw_text):
        def record_line(self, gc, x, y, s, *args, **kwargs):
            lines.append(s)
            return draw_text(self, gc, x, y, s, *args, **kwargs)

        return record_line

    def record(self, renderer):
        lines.clear()
        draw(self, renderer)
        if self.axes is not None and self in self.axes.texts:
            drawn[self] = [*lines], self.get_window_extent(renderer), self.axes.bbox.frozen()

    for renderer in (RendererAgg, RendererBase):  # the second draws a text with an outline
        monkeypatch.setattr(renderer, "draw_text", recorded(renderer.draw_text))
    monkeypatch.setattr(Text, "draw", record)

    def look(figure, draw_it=None) -> list[list[str]]:
        drawn.clear()
        with matplotlib_defaults():  # as the preview and an export draw it (#2652)
            (draw_it or figure.canvas.draw)()
        found = []
        for ax in (ax for ax in figure.axes if ax.texts):
            mine = {text: drawn[text] for text in ax.texts if text in drawn}
            for text, (said, box, panel) in mine.items():
                panel = panel.padded(1e-6)  # a text can end at the edge, to a rounding error
                if text.get_path_effects():
                    box = box.padded(0.75 * figure.dpi / 72)  # its outline is inside too
                whole = text.get_text()  # the dot between two parts goes with the space
                assert " ".join(said) == (whole if len(said) == 1 else whole.replace(" ·", ""))
                assert box.x0 >= panel.x0 and box.x1 <= panel.x1, (said, box, panel)
                assert box.y0 >= panel.y0 and box.y1 <= panel.y1, (said, box, panel)
            boxes = [box for _said, box, _panel in mine.values()]
            assert len(boxes) < 2 or not boxes[0].overlaps(boxes[1])
            found.append([line for said, _box, _panel in mine.values() for line in said])
        return found

    return look


@pytest.fixture
def page(qtbot, store):
    from tether.gui import theme
    from tether.gui.analysis_section import AnalysisSection

    theme.install()  # the width of the page and of its settings depends on the fonts
    page = AnalysisSection()
    qtbot.addWidget(page.widget)
    page.set_project(store[0])
    page.set_plot(TDP)
    yield page
    page.close()


def _whole(lines) -> bool:
    """Whether both texts were drawn: the counts, then the note."""
    said = " ".join(lines)
    return " transitions" in said and " N = " in said and said.endswith(SMOOTHED)


@pytest.mark.gui
@pytest.mark.parametrize("numbers", ["as_counted", "larger_numbers"])
def test_the_text_is_whole_at_the_smallest_page(qtbot, request, store, writing, numbers) -> None:
    if numbers == "larger_numbers":
        request.getfixturevalue(numbers)
    page = request.getfixturevalue("page")
    page.widget.resize(640, 480)
    with qtbot.waitExposed(page.widget):
        page.widget.show()
    (lines,) = writing(page.figure)
    assert _whole(lines)
    assert len(lines) > 2  # at least one of the two texts has two lines here
    assert ("N = 567" in " ".join(lines)) == (numbers == "larger_numbers")


@pytest.mark.gui
def test_the_text_follows_the_size_of_the_window(qtbot, page, writing) -> None:
    page.widget.resize(1280, 700)
    with qtbot.waitExposed(page.widget):
        page.widget.show()
    figure = page.figure
    (wide,) = writing(figure)
    assert _whole(wide) and len(wide) == 2
    page.widget.resize(640, 480)
    qtbot.waitUntil(lambda: page._canvas.width() < 400)

    def in_two_lines() -> None:  # the page gives the plot its height only after a draw
        (narrow,) = writing(figure)
        assert _whole(narrow) and len(narrow) > 2

    qtbot.waitUntil(in_two_lines)
    page.widget.resize(1280, 700)
    qtbot.waitUntil(lambda: page._canvas.width() > 400)
    assert page.figure is figure and writing(figure) == [wide]


@pytest.mark.gui
@pytest.mark.parametrize("width", [1000, 1280])
def test_the_text_of_three_layers_is_whole(qtbot, store, page, writing, width) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from tether.services.plots import compose_plot

    figure = compose_plot(store[0], TDP, _layers(store, 3), model_name="vbconhmm").figure
    page.widget.resize(width, 700)
    with qtbot.waitExposed(page.widget):
        page.widget.show()
    figure.set_size_inches(page.figure.get_size_inches())
    figure.set_dpi(page.figure.dpi)
    found = writing(figure, FigureCanvasAgg(figure).draw)
    assert len(found) == 3 and all(_whole(lines) for lines in found)


@pytest.mark.parametrize("count", [1, 3])
def test_no_size_shows_a_part_of_a_text(store, writing, count) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from tether.services.plots import compose_plot

    figure = compose_plot(store[0], TDP, _layers(store, count), model_name="vbconhmm").figure
    draw = FigureCanvasAgg(figure).draw
    figure.set_dpi(100)
    for ax in figure.axes:
        for text in ax.texts:
            text.set_in_layout(False)  # as the preview of the page does
    seen = set()
    sizes = [(width, 4.8) for width in np.linspace(1.6, 12.0, 14)]
    for size in [(6.4, 1.6), (6.4, 2.0), *sizes, (12.0, 8.0)]:  # low panels too
        figure.set_size_inches(size)
        for lines in writing(figure, draw):  # which checks that each drawn text is whole
            seen.add(len(lines))
    assert 0 in seen  # a panel that is too narrow has no text
    assert max(seen) > 2  # and in a wider one a text has two lines
    assert all(_whole(lines) and len(lines) == 2 for lines in writing(figure, draw))  # it came back


@pytest.mark.usefixtures("larger_numbers")
@pytest.mark.parametrize(("inches", "in_two"), [(2.8, True), (6.4, False)])
def test_two_lines_have_an_outline_that_shows_them_on_a_bright_spot(store, inches, in_two) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from tether.services.plots import compose_plot

    figure = compose_plot(store[0], TDP, _layers(store, 1), model_name="vbconhmm").figure
    figure.set_dpi(100)
    figure.set_size_inches(inches, 4.8)
    for text in figure.axes[0].texts:
        text.set_in_layout(False)  # as the preview of the page does
    ax, canvas = figure.axes[0], FigureCanvasAgg(figure)
    ax.set_facecolor("yellow")
    ax.collections[0].set_alpha(0)  # the whole panel is one bright spot
    for line in ax.lines:
        line.set_visible(False)
    canvas.draw()
    image = np.asarray(canvas.buffer_rgba())[::-1, :, :3].astype(int)
    for text in ax.texts:
        box = text.get_window_extent()
        middle = (box.y0 + box.y1) / 2
        for low, high in ((box.y0, middle), (middle, box.y1)):  # each of the two lines
            part = image[round(low) : round(high), round(box.x0) : round(box.x1)]
            assert ((part.max(axis=2) < 90).mean() > 0.05) == in_two


def test_a_low_panel_draws_no_text_over_another_or_over_its_edge(store, writing) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from tether.services.plots import compose_plot

    found = {}
    for smooth in (0, 2):
        layers, settings = _layers(store, 1), {"smooth": smooth}
        plot = compose_plot(store[0], TDP, layers, model_name="vbconhmm", settings=settings)
        plot.figure.set_dpi(100)
        for top in (0.45, 0.5, 0.55, 0.6, 0.7):  # panels of 13 to 76 pixels
            plot.figure.axes[0].set_ylim(0.4, top)
            (lines,) = writing(plot.figure, FigureCanvasAgg(plot.figure).draw)
            found[smooth, top] = len(lines)
    assert found[0, 0.45] == 1  # room for one line
    assert found[2, 0.45] == 0  # and none for two
    assert found[2, 0.5] == found[2, 0.55] == found[2, 0.7] == 2


@pytest.mark.parametrize("count", range(1, 7))
def test_an_exported_figure_keeps_one_line_for_each_text(store, writing, tmp_path, count) -> None:
    from matplotlib.text import Annotation

    from tether.services.plots import compose_plot

    places = []
    for plain in (True, False):
        figure = compose_plot(store[0], TDP, _layers(store, count), model_name="vbconhmm").figure
        texts = [text for ax in figure.axes for text in ax.texts]
        if plain:  # the figure as it was before these texts could have two lines
            for text in texts:
                text.__class__ = Annotation
        found = writing(figure, lambda figure=figure: figure.savefig(tmp_path / "out.png", dpi=200))
        assert len(texts) == 2 * count and len(found) == count
        assert all(_whole(lines) and len(lines) == 2 for lines in found)
        places.append([ax.get_position().bounds for ax in figure.axes])
    assert np.array(places[0]) == pytest.approx(np.array(places[1]), abs=1e-9)
